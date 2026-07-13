#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Valida o manifesto de deploy (deploy/manifest.json) antes de publicar.

Usa apenas a biblioteca padrão do Python, então roda em segundos no CI sem
instalar a ArcGIS API. Sai com código 1 se houver erros.

Uso:
  python deploy/validate_manifest.py [caminho/do/manifest.json]
"""

import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent

ACOES_VALIDAS = {"upload_file", "publish_data", "publish_sd", "update_item_json"}
NIVEIS_COMPARTILHAMENTO = {"private", "org", "public"}
RE_CHAVE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

TIPOS_DADOS_CONHECIDOS = {"GeoJson", "CSV", "Shapefile", "File Geodatabase"}
EXTENSAO_PARA_TIPO = {".geojson": "GeoJson", ".csv": "CSV"}
# Mesma normalização usada pelo deploy.py: aceita variações de caixa.
TIPOS_CANONICOS = {
    "geojson": "GeoJson",
    "csv": "CSV",
    "shapefile": "Shapefile",
    "file geodatabase": "File Geodatabase",
    "filegeodatabase": "File Geodatabase",
}
TAG_RESERVADA = "ghdeploy-"

TIPOS_JSON_COMUNS = {
    "Web Map",
    "Web Scene",
    "Web Mapping Application",
    "Dashboard",
    "Web Experience",
    "StoryMap",
    "Form",
}

CAMPOS_CONHECIDOS = {
    "key",
    "action",
    "title",
    "source",
    "folder",
    "item_type",
    "file_type",
    "snippet",
    "description",
    "tags",
    "sharing",
    "groups",
    "publish_parameters",
}

CAMPOS_TOPO_CONHECIDOS = {"default_folder", "items"}


def main():
    caminho = Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "deploy" / "manifest.json"
    erros = []
    avisos = []

    if not caminho.exists():
        print(f"ERRO: manifesto não encontrado: {caminho}")
        return 1

    try:
        with open(caminho, encoding="utf-8") as f:
            manifesto = json.load(f)
    except json.JSONDecodeError as exc:
        print(f"ERRO: o manifesto não é um JSON válido: {exc}")
        return 1

    if not isinstance(manifesto, dict):
        print("ERRO: o manifesto precisa ser um objeto JSON")
        return 1

    for campo in manifesto:
        if campo not in CAMPOS_TOPO_CONHECIDOS:
            avisos.append(f'campo desconhecido no topo do manifesto: "{campo}"')

    pasta_padrao = manifesto.get("default_folder")
    if pasta_padrao is not None and not isinstance(pasta_padrao, str):
        erros.append('"default_folder" precisa ser texto')

    itens = manifesto.get("items")
    if not isinstance(itens, list) or not itens:
        print('ERRO: o manifesto precisa ter uma lista "items" não vazia')
        return 1

    chaves_vistas = set()
    for indice, entrada in enumerate(itens):
        rotulo = f"items[{indice}]"
        if not isinstance(entrada, dict):
            erros.append(f"{rotulo}: precisa ser um objeto")
            continue

        chave = entrada.get("key")
        if chave:
            rotulo = f'"{chave}"'

        for campo in entrada:
            if campo not in CAMPOS_CONHECIDOS:
                avisos.append(f'{rotulo}: campo desconhecido "{campo}" (erro de digitação?)')

        # key
        if not isinstance(chave, str) or not chave:
            erros.append(f'{rotulo}: "key" é obrigatório')
        elif not RE_CHAVE.match(chave):
            erros.append(
                f'{rotulo}: "key" deve conter apenas letras minúsculas, números, '
                f'hífen e underline (recebido: "{chave}")'
            )
        elif chave in chaves_vistas:
            erros.append(f'{rotulo}: "key" duplicada no manifesto')
        else:
            chaves_vistas.add(chave)

        # action
        acao = entrada.get("action")
        if acao not in ACOES_VALIDAS:
            erros.append(
                f'{rotulo}: "action" inválida ({acao!r}); use uma de: {sorted(ACOES_VALIDAS)}'
            )
            continue

        # title
        if not isinstance(entrada.get("title"), str) or not entrada.get("title"):
            erros.append(f'{rotulo}: "title" é obrigatório')

        # source
        origem_rel = entrada.get("source")
        origem = None
        if not isinstance(origem_rel, str) or not origem_rel:
            erros.append(f'{rotulo}: "source" é obrigatório e precisa ser texto')
            origem_rel = None
        else:
            origem = (RAIZ / origem_rel).resolve()
            if not origem.is_relative_to(RAIZ):
                erros.append(f"{rotulo}: arquivo de origem fora do repositório: {origem_rel}")
                origem = None
            elif not origem.is_file():
                erros.append(f"{rotulo}: arquivo de origem não encontrado: {origem_rel}")
                origem = None

        # regras por ação
        if acao == "publish_sd" and origem_rel and not origem_rel.lower().endswith(".sd"):
            erros.append(f'{rotulo}: publish_sd exige um arquivo .sd (recebido: {origem_rel})')

        if acao == "publish_data" and origem_rel:
            extensao = Path(origem_rel).suffix.lower()
            tipo_bruto = entrada.get("file_type")
            tipo = (
                TIPOS_CANONICOS.get(str(tipo_bruto).strip().lower(), tipo_bruto)
                if tipo_bruto
                else EXTENSAO_PARA_TIPO.get(extensao)
            )
            if not tipo:
                erros.append(
                    f'{rotulo}: defina "file_type" (ex.: "Shapefile", "File Geodatabase") '
                    f"pois a extensão {extensao} não permite inferir o tipo"
                )
            elif tipo not in TIPOS_DADOS_CONHECIDOS:
                avisos.append(
                    f'{rotulo}: file_type "{tipo}" não está na lista de tipos testados '
                    f"({sorted(TIPOS_DADOS_CONHECIDOS)})"
                )
            if tipo == "CSV" and not entrada.get("publish_parameters"):
                avisos.append(
                    f"{rotulo}: CSV sem publish_parameters — o deploy vai gerar os "
                    "parâmetros automaticamente via analyze do portal"
                )

        if acao in {"upload_file", "update_item_json"}:
            if not isinstance(entrada.get("item_type"), str) or not entrada.get("item_type"):
                erros.append(f'{rotulo}: "item_type" é obrigatório para {acao}')
            elif acao == "update_item_json" and entrada["item_type"] not in TIPOS_JSON_COMUNS:
                avisos.append(
                    f'{rotulo}: item_type "{entrada["item_type"]}" não está entre os tipos '
                    f"JSON comuns ({sorted(TIPOS_JSON_COMUNS)}); confirme se está correto"
                )

        if acao == "update_item_json" and origem:
            try:
                json.loads(origem.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                erros.append(f"{rotulo}: o arquivo de origem não é um JSON válido ({exc})")

        # campos opcionais
        nivel = entrada.get("sharing", "private")
        if nivel not in NIVEIS_COMPARTILHAMENTO:
            erros.append(
                f'{rotulo}: "sharing" inválido ({nivel!r}); use um de: '
                f"{sorted(NIVEIS_COMPARTILHAMENTO)}"
            )

        grupos = entrada.get("groups", [])
        if not isinstance(grupos, list) or any(not isinstance(g, str) for g in grupos):
            erros.append(f'{rotulo}: "groups" precisa ser uma lista de nomes de grupos')

        tags = entrada.get("tags", [])
        if not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
            erros.append(f'{rotulo}: "tags" precisa ser uma lista de textos')
        else:
            for tag in tags:
                if tag.startswith(TAG_RESERVADA):
                    erros.append(
                        f'{rotulo}: a tag "{tag}" usa o prefixo reservado '
                        f'"{TAG_RESERVADA}" (controle interno do deploy)'
                    )

        params = entrada.get("publish_parameters")
        if params is not None and not isinstance(params, dict):
            erros.append(f'{rotulo}: "publish_parameters" precisa ser um objeto JSON')

        pasta = entrada.get("folder")
        if pasta is not None and not isinstance(pasta, str):
            erros.append(f'{rotulo}: "folder" precisa ser texto')

    for aviso in avisos:
        print(f"AVISO: {aviso}")
    for erro in erros:
        print(f"ERRO: {erro}")

    if erros:
        print(f"\nManifesto INVÁLIDO: {len(erros)} erro(s), {len(avisos)} aviso(s).")
        return 1
    print(f"\nManifesto válido: {len(itens)} item(ns), {len(avisos)} aviso(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
