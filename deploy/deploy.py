#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Deploy automático de conteúdo versionado no GitHub para o ArcGIS Enterprise.

Lê o manifesto (deploy/manifest.json) e cria ou atualiza itens no portal de
forma idempotente: cada entrada do manifesto tem uma chave única ("key") que
é gravada como tag (ghdeploy-<key>) no item do portal. Nos deploys seguintes
o item é localizado por essa tag e atualizado — nunca duplicado.

Ações suportadas:
  upload_file       envia um arquivo como item do portal (PDF, ZIP, etc.)
  publish_data      envia dados (GeoJSON, CSV, Shapefile/FGDB zipados) e
                    publica/sobrescreve uma Hosted Feature Layer
  publish_sd        envia um Service Definition (.sd) e publica/sobrescreve
                    o serviço correspondente
  update_item_json  cria/atualiza um item cujo conteúdo é JSON
                    (Web Map, Dashboard, Web Experience, etc.)

Variáveis de ambiente:
  ARCGIS_URL         URL do portal (ex.: https://portal.orgao.gov.br/portal)
  ARCGIS_USERNAME    usuário de deploy
  ARCGIS_PASSWORD    senha do usuário de deploy
  ARCGIS_VERIFY_SSL  "false" para portal com certificado autoassinado (padrão: "true")
  DEPLOY_ONLY        publicar somente estas chaves, separadas por vírgula (opcional)
  DRY_RUN            "true" para simulação sem alterar o portal (opcional)

Uso local:
  export ARCGIS_URL=... ARCGIS_USERNAME=... ARCGIS_PASSWORD=...
  python deploy/deploy.py [--dry-run] [--only chave1,chave2] [--manifest caminho]
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
TAG_PREFIX = "ghdeploy-"

ACOES_VALIDAS = {"upload_file", "publish_data", "publish_sd", "update_item_json"}
NIVEIS_COMPARTILHAMENTO = {"private", "org", "public"}

EXTENSAO_PARA_TIPO = {
    ".geojson": "GeoJson",
    ".csv": "CSV",
}

# Aceita variações de caixa no manifesto ("csv", "GEOJSON"...) e devolve o
# nome canônico que o portal espera.
TIPOS_CANONICOS = {
    "geojson": "GeoJson",
    "csv": "CSV",
    "shapefile": "Shapefile",
    "file geodatabase": "File Geodatabase",
    "filegeodatabase": "File Geodatabase",
}

RE_TOKEN = re.compile(r"token=[^&\s\"']+", re.IGNORECASE)


def log(mensagem=""):
    print(mensagem, flush=True)


def ocultar_tokens(texto):
    """Remove tokens de portal que possam aparecer em URLs de mensagens de erro."""
    return RE_TOKEN.sub("token=***", str(texto))


def eh_verdadeiro(valor):
    return str(valor).strip().lower() in {"1", "true", "yes", "sim"}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Deploy de conteúdo do GitHub para o ArcGIS Enterprise"
    )
    parser.add_argument(
        "--manifest",
        default=str(RAIZ / "deploy" / "manifest.json"),
        help="Caminho do manifesto (padrão: deploy/manifest.json)",
    )
    parser.add_argument(
        "--only",
        default=os.environ.get("DEPLOY_ONLY", ""),
        help="Publicar somente estas chaves, separadas por vírgula",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=eh_verdadeiro(os.environ.get("DRY_RUN", "")),
        help="Simulação: mostra o que seria feito sem alterar o portal",
    )
    return parser.parse_args()


def carregar_manifesto(caminho):
    caminho = Path(caminho)
    if not caminho.exists():
        raise FileNotFoundError(f"manifesto não encontrado: {caminho}")
    with open(caminho, encoding="utf-8") as f:
        manifesto = json.load(f)
    if not isinstance(manifesto.get("items"), list) or not manifesto["items"]:
        raise ValueError('o manifesto precisa ter uma lista "items" não vazia')
    return manifesto


def resolver_origem(entrada):
    relativo = entrada.get("source")
    if not isinstance(relativo, str) or not relativo:
        raise ValueError('"source" é obrigatório')
    origem = (RAIZ / relativo).resolve()
    # Confina a origem ao repositório: um "source" com "../" ou caminho
    # absoluto poderia publicar no portal arquivos do runner que não fazem
    # parte do projeto (ex.: credenciais).
    if not origem.is_relative_to(RAIZ):
        raise ValueError(f"arquivo de origem fora do repositório: {relativo}")
    if not origem.is_file():
        raise FileNotFoundError(f"arquivo de origem não encontrado: {relativo}")
    return origem


def conectar(url, usuario, senha, verificar_ssl, tentativas=4):
    from arcgis.gis import GIS

    if not verificar_ssl:
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass

    ultima_excecao = None
    for tentativa in range(1, tentativas + 1):
        try:
            return GIS(url, usuario, senha, verify_cert=verificar_ssl)
        except Exception as exc:  # noqa: BLE001 - repassa após esgotar tentativas
            mensagem = ocultar_tokens(exc)
            # Credencial errada não melhora com retry — e insistir pode
            # bloquear a conta de deploy no portal.
            if "invalid username or password" in mensagem.lower() or (
                "unable to generate token" in mensagem.lower()
            ):
                raise ConnectionError(
                    f"falha de autenticação em {url}: {mensagem} — confira os secrets "
                    "ARCGIS_USERNAME/ARCGIS_PASSWORD (sem novas tentativas, para não "
                    "bloquear a conta de deploy)"
                ) from exc
            ultima_excecao = mensagem
            if tentativa == tentativas:
                break
            espera = 2**tentativa
            log(f"Falha ao conectar no portal ({mensagem}); nova tentativa em {espera}s...")
            time.sleep(espera)
    raise ConnectionError(f"não foi possível conectar em {url}: {ultima_excecao}")


def listar_pastas(gis):
    nomes = []
    try:
        for pasta in gis.users.me.folders:
            nome = (
                pasta.get("title")
                if isinstance(pasta, dict)
                else getattr(pasta, "name", None) or getattr(pasta, "title", None)
            )
            if nome:
                nomes.append(nome)
    except Exception as exc:  # noqa: BLE001
        log(f"  aviso: não foi possível listar as pastas do usuário ({ocultar_tokens(exc)})")
    return nomes


def inventario_do_usuario(gis):
    """Lista todo o conteúdo do usuário de deploy, pasta a pasta.

    A busca do portal (gis.content.search) usa um índice atualizado de forma
    assíncrona: um item criado há poucos segundos pode não aparecer, o que
    faria o deploy recriá-lo em duplicidade. A listagem direta de conteúdo é
    imediatamente consistente, então serve de reforço para a busca.
    """
    itens = []
    me = gis.users.me
    for pasta in [None] + listar_pastas(gis):
        try:
            itens.extend(me.items(folder=pasta, max_items=500))
        except Exception:
            continue
    return itens


def localizar_por_tag(gis, chave, inventario):
    """Retorna os itens marcados com ghdeploy-<chave>, do mais antigo ao mais novo."""
    tag = TAG_PREFIX + chave
    achados = {}
    try:
        for item in gis.content.search(query=f'tags:"{tag}"', max_items=50):
            if tag in (item.tags or []):
                achados[item.itemid] = item
    except Exception as exc:  # noqa: BLE001 - a listagem direta cobre a falha
        log(f"  aviso: busca no portal falhou ({ocultar_tokens(exc)}); usando a listagem direta")
    for item in inventario:
        if tag in (item.tags or []):
            achados.setdefault(item.itemid, item)
    return sorted(achados.values(), key=lambda i: getattr(i, "created", 0) or 0)


def escolher_existente(existentes, tipo, chave):
    """Escolhe o item do portal a atualizar, exigindo tipo compatível."""
    candidatos = [i for i in existentes if i.type == tipo]
    if not candidatos and existentes:
        tipos = sorted({i.type for i in existentes})
        raise RuntimeError(
            f'há item(ns) no portal com a tag {TAG_PREFIX}{chave}, mas do(s) tipo(s) '
            f'{tipos}, e o manifesto pede "{tipo}". Ajuste o manifesto ou exclua o(s) '
            "item(ns) no portal."
        )
    if len(candidatos) > 1:
        log(
            f"  aviso: {len(candidatos)} itens com a tag {TAG_PREFIX}{chave} e tipo "
            f'"{tipo}" no portal; usando o mais antigo ({candidatos[0].itemid}). '
            "Exclua os duplicados no portal."
        )
    return candidatos[0] if candidatos else None


def montar_props(entrada):
    tags = [str(t) for t in entrada.get("tags", [])]
    tag_chave = TAG_PREFIX + entrada["key"]
    if tag_chave not in tags:
        tags.append(tag_chave)
    props = {"title": entrada["title"], "tags": ",".join(tags)}
    if entrada.get("snippet"):
        props["snippet"] = entrada["snippet"]
    if entrada.get("description"):
        props["description"] = entrada["description"]
    return props


def garantir_pasta(gis, nome):
    """Garante que a pasta existe no portal; retorna o nome utilizável ou None (raiz)."""
    if not nome:
        return None
    try:
        if nome in listar_pastas(gis):
            return nome
        try:
            gis.content.folders.create(nome)
        except AttributeError:
            gis.content.create_folder(nome)
        log(f'  pasta "{nome}" criada no portal')
        return nome
    except Exception as exc:  # noqa: BLE001 - pasta não é essencial para o deploy
        log(
            f'  aviso: não foi possível criar/verificar a pasta "{nome}" '
            f"({ocultar_tokens(exc)}); o item será criado na raiz do usuário"
        )
        return None


def garantir_tag(item, chave):
    """Garante que o item (ex.: serviço publicado) carrega a tag de deploy."""
    tag = TAG_PREFIX + chave
    tags = [str(t) for t in (item.tags or [])]
    if tag not in tags:
        item.update(item_properties={"tags": ",".join(tags + [tag])})


def aplicar_compartilhamento(gis, item, nivel, nomes_grupos):
    if nivel not in NIVEIS_COMPARTILHAMENTO:
        raise ValueError(
            f'sharing "{nivel}" inválido; use um de: {sorted(NIVEIS_COMPARTILHAMENTO)}'
        )
    grupos = []
    for nome in nomes_grupos or []:
        achados = [g for g in gis.groups.search(f'title:"{nome}"') if g.title == nome]
        if not achados:
            log(f'  aviso: grupo "{nome}" não encontrado no portal; compartilhamento ignorado')
            continue
        grupos.append(achados[0])
    try:
        item.share(
            everyone=(nivel == "public"),
            org=(nivel in {"org", "public"}),
            groups=grupos,
        )
    except AttributeError:
        # API do Python >= 2.3: item.share foi substituído por item.sharing
        from arcgis.gis import SharingLevel

        mapa = {
            "private": SharingLevel.PRIVATE,
            "org": SharingLevel.ORG,
            "public": SharingLevel.EVERYONE,
        }
        item.sharing.sharing_level = mapa[nivel]
        for grupo in grupos:
            item.sharing.groups.add(grupo)
    log(f"  compartilhamento aplicado: {nivel}"
        + (f" + grupos {[g.title for g in grupos]}" if grupos else ""))


def normalizar_tipo(tipo):
    if not tipo:
        return tipo
    return TIPOS_CANONICOS.get(str(tipo).strip().lower(), tipo)


def inferir_tipo_dado(entrada, origem):
    tipo = normalizar_tipo(entrada.get("file_type")) or EXTENSAO_PARA_TIPO.get(
        origem.suffix.lower()
    )
    if not tipo:
        raise ValueError(
            f'não foi possível inferir o tipo do arquivo "{origem.name}"; '
            'defina "file_type" no manifesto (ex.: "Shapefile", "File Geodatabase")'
        )
    return tipo


def parametros_publicacao_csv(gis, item_fonte, params):
    """CSV precisa de publish parameters (campos de coordenadas); usa o analyze do portal."""
    if params:
        return params
    log("  analisando o CSV no portal para gerar os parâmetros de publicação...")
    analise = gis.content.analyze(item=item_fonte, file_type="csv")
    return analise["publishParameters"]


def nome_do_servico(item_servico):
    """Extrai o nome interno do serviço a partir da URL (…/rest/services/<nome>/FeatureServer).

    Varre de trás para frente: o segmento "<Tipo>Server" é o último da URL, e
    varrer do início confundiria com "/server/" do Web Adaptor.
    """
    url = getattr(item_servico, "url", None) or ""
    partes = [p for p in url.split("/") if p]
    for indice in range(len(partes) - 1, 0, -1):
        if partes[indice].lower().endswith("server"):
            return partes[indice - 1]
    return None


def acao_upload_file(gis, entrada, existentes, pasta, props, origem):
    existente = escolher_existente(existentes, entrada["item_type"], entrada["key"])
    if existente:
        existente.update(item_properties=props, data=str(origem))
        return existente, "atualizado"
    pasta = garantir_pasta(gis, pasta)
    props = dict(props)
    props["type"] = entrada["item_type"]
    item = gis.content.add(props, data=str(origem), folder=pasta)
    return item, "criado"


def acao_publish_data(gis, entrada, existentes, pasta, props, origem):
    tipo = inferir_tipo_dado(entrada, origem)
    servico_existente = next((i for i in existentes if i.type == "Feature Service"), None)
    fonte = escolher_existente(
        [i for i in existentes if i.type != "Feature Service"], tipo, entrada["key"]
    )
    params = entrada.get("publish_parameters")

    if not fonte and servico_existente:
        raise RuntimeError(
            f'o serviço "{servico_existente.title}" existe no portal, mas o item de dados '
            "fonte não foi encontrado. Exclua o serviço no portal (ou restaure o item fonte) "
            "e rode o deploy novamente."
        )

    if fonte:
        fonte.update(item_properties=props, data=str(origem))
        if servico_existente:
            log("  item de dados atualizado; sobrescrevendo o serviço publicado...")
            if params:
                log(
                    "  aviso: publish_parameters valem apenas na primeira publicação "
                    "e foram ignorados no overwrite"
                )
            # No overwrite a própria API reconstrói os parâmetros preservando o
            # nome do serviço — passar parâmetros junto pula essa reconstrução.
            # Exceção: para GeoJSON a API derivaria o nome do título atual do
            # item, então o nome do serviço existente precisa ser fixado.
            params_overwrite = None
            if tipo == "GeoJson":
                nome = nome_do_servico(servico_existente)
                if nome:
                    params_overwrite = {"name": nome}
            servico = fonte.publish(publish_parameters=params_overwrite, overwrite=True)
        else:
            log("  item de dados atualizado; serviço não encontrado, publicando...")
            if tipo == "CSV":
                params = parametros_publicacao_csv(gis, fonte, params)
            servico = fonte.publish(publish_parameters=params)
        status = "atualizado"
    else:
        pasta = garantir_pasta(gis, pasta)
        props_fonte = dict(props)
        props_fonte["type"] = tipo
        fonte = gis.content.add(props_fonte, data=str(origem), folder=pasta)
        log("  item de dados criado; publicando a feature layer...")
        if tipo == "CSV":
            params = parametros_publicacao_csv(gis, fonte, params)
        servico = fonte.publish(publish_parameters=params)
        status = "criado"

    garantir_tag(servico, entrada["key"])
    return servico, status


def acao_publish_sd(gis, entrada, existentes, pasta, props, origem):
    sd = escolher_existente(
        [i for i in existentes if i.type != "Feature Service"],
        "Service Definition",
        entrada["key"],
    )
    if sd:
        sd.update(item_properties=props, data=str(origem))
        log("  Service Definition atualizado; sobrescrevendo o serviço...")
        servico = sd.publish(overwrite=True)
        status = "atualizado"
    else:
        pasta = garantir_pasta(gis, pasta)
        props_sd = dict(props)
        props_sd["type"] = "Service Definition"
        sd = gis.content.add(props_sd, data=str(origem), folder=pasta)
        log("  Service Definition enviado; publicando o serviço...")
        servico = sd.publish()
        status = "criado"
    garantir_tag(servico, entrada["key"])
    return servico, status


def acao_update_item_json(gis, entrada, existentes, pasta, props, origem):
    texto = origem.read_text(encoding="utf-8")
    json.loads(texto)  # falha cedo se o arquivo não for JSON válido
    props = dict(props)
    props["text"] = texto
    existente = escolher_existente(existentes, entrada["item_type"], entrada["key"])
    if existente:
        existente.update(item_properties=props)
        return existente, "atualizado"
    pasta = garantir_pasta(gis, pasta)
    props["type"] = entrada["item_type"]
    item = gis.content.add(props, folder=pasta)
    return item, "criado"


ACOES = {
    "upload_file": acao_upload_file,
    "publish_data": acao_publish_data,
    "publish_sd": acao_publish_sd,
    "update_item_json": acao_update_item_json,
}


def url_do_item(gis, item):
    return f"{gis.url.rstrip('/')}/home/item.html?id={item.itemid}"


def processar_item(gis, entrada, pasta_padrao, dry_run, inventario):
    chave = entrada["key"]
    acao = entrada["action"]
    if acao not in ACOES:
        raise ValueError(f'ação "{acao}" inválida; use uma de: {sorted(ACOES_VALIDAS)}')
    pasta = entrada.get("folder") or pasta_padrao
    log(f"\n=== {chave} ({acao}) ===")

    origem = resolver_origem(entrada)  # valida a origem também no modo simulação
    existentes = localizar_por_tag(gis, chave, inventario)
    if dry_run:
        plano = (
            f"atualizaria o item existente ({existentes[0].itemid})"
            if existentes
            else "criaria um novo item"
        )
        log(f"  [simulação] {plano}")
        return {"chave": chave, "acao": acao, "status": "simulado", "detalhe": plano}

    props = montar_props(entrada)
    item, status = ACOES[acao](gis, entrada, existentes, pasta, props, origem)
    aplicar_compartilhamento(
        gis, item, entrada.get("sharing", "private"), entrada.get("groups")
    )
    log(f"  {status}: {item.title} ({item.itemid})")
    return {
        "chave": chave,
        "acao": acao,
        "status": status,
        "id": item.itemid,
        "url": url_do_item(gis, item),
        "detalhe": "",
    }


def celula_md(texto, limite=300):
    """Deixa um valor seguro para a tabela Markdown do resumo."""
    texto = ocultar_tokens(texto)
    texto = texto.replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return (texto[: limite - 1] + "…") if len(texto) > limite else texto


def escrever_resumo(resultados, dry_run):
    titulo = "## Resumo do deploy" + (" (simulação)" if dry_run else "")
    linhas = [titulo, "", "| Chave | Ação | Status | Item | Detalhe |", "|---|---|---|---|---|"]
    for r in resultados:
        item_md = f"[{r['id']}]({r['url']})" if r.get("id") else "—"
        linhas.append(
            f"| `{celula_md(r['chave'])}` | {celula_md(r['acao'])} | {r['status']} "
            f"| {item_md} | {celula_md(r.get('detalhe') or '')} |"
        )
    texto = "\n".join(linhas) + "\n"

    log("\n" + texto)
    caminho_resumo = os.environ.get("GITHUB_STEP_SUMMARY")
    if caminho_resumo:
        with open(caminho_resumo, "a", encoding="utf-8") as f:
            f.write(texto)


def dry_run_offline(itens, pasta_padrao):
    log("Simulação OFFLINE (sem credenciais do portal): listando o plano de deploy.\n")
    falhas = []
    for entrada in itens:
        chave = entrada.get("key", "?")
        pasta = entrada.get("folder") or pasta_padrao
        try:
            resolver_origem(entrada)
            situacao = "ok"
        except Exception as exc:  # noqa: BLE001
            situacao = str(exc)
            falhas.append(chave)
        log(
            f"- {chave}: {entrada.get('action', '?')} de {entrada.get('source', '?')} "
            f'-> pasta "{pasta or "(raiz)"}" [{situacao}]'
        )
    if falhas:
        log(f"\nERRO: problemas na origem dos itens: {', '.join(falhas)}")
        return 1
    log("\nPlano válido. Configure ARCGIS_URL/ARCGIS_USERNAME/ARCGIS_PASSWORD para o deploy real.")
    return 0


def main():
    args = parse_args()
    manifesto = carregar_manifesto(args.manifest)
    itens = manifesto["items"]
    pasta_padrao = manifesto.get("default_folder")

    filtro = [c.strip() for c in args.only.split(",") if c.strip()]
    if filtro:
        chaves_existentes = {e.get("key") for e in itens if isinstance(e, dict)}
        desconhecidas = [c for c in filtro if c not in chaves_existentes]
        if desconhecidas:
            log(f"ERRO: chaves não encontradas no manifesto: {', '.join(desconhecidas)}")
            return 2
        itens = [e for e in itens if e.get("key") in filtro]
        log(f"Filtro ativo: publicando somente {', '.join(filtro)}")

    url = os.environ.get("ARCGIS_URL", "").strip()
    usuario = os.environ.get("ARCGIS_USERNAME", "").strip()
    senha = os.environ.get("ARCGIS_PASSWORD", "")
    verificar_ssl = os.environ.get("ARCGIS_VERIFY_SSL", "true").strip().lower() not in {
        "false",
        "0",
        "no",
        "nao",
        "não",
    }

    if args.dry_run and not (url and usuario and senha):
        return dry_run_offline(itens, pasta_padrao)

    if not (url and usuario and senha):
        log(
            "ERRO: defina as variáveis de ambiente ARCGIS_URL, ARCGIS_USERNAME e "
            "ARCGIS_PASSWORD (no GitHub, cadastre-as como secrets do repositório ou "
            "do environment usado pelo workflow)."
        )
        return 2

    log(f"Conectando em {url} (verificação SSL: {'ativada' if verificar_ssl else 'DESATIVADA'})...")
    gis = conectar(url, usuario, senha, verificar_ssl)
    log(f"Conectado como {gis.users.me.username}.")
    if args.dry_run:
        log("Modo simulação: nenhum item será criado ou alterado.")

    log("Levantando o conteúdo atual do usuário de deploy no portal...")
    inventario = inventario_do_usuario(gis)
    log(f"{len(inventario)} item(ns) no portal pertencentes ao usuário de deploy.")

    resultados = []
    houve_erro = False
    for entrada in itens:
        try:
            resultados.append(
                processar_item(gis, entrada, pasta_padrao, args.dry_run, inventario)
            )
        except Exception as exc:  # noqa: BLE001 - registra e segue para o próximo item
            houve_erro = True
            log(ocultar_tokens(traceback.format_exc()))
            resultados.append(
                {
                    "chave": entrada.get("key", "?") if isinstance(entrada, dict) else "?",
                    "acao": entrada.get("action", "?") if isinstance(entrada, dict) else "?",
                    "status": "ERRO",
                    "detalhe": ocultar_tokens(exc),
                }
            )

    escrever_resumo(resultados, args.dry_run)
    if houve_erro:
        log("Deploy finalizado COM ERROS (veja o resumo acima).")
        return 1
    log("Deploy finalizado com sucesso.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
