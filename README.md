# Integração ArcGIS — Deploy automático GitHub → ArcGIS Enterprise

Este repositório publica conteúdo geográfico **automaticamente** no ArcGIS
Enterprise a cada alteração relevante na branch `main` (mudanças em
`content/`, `deploy/` ou no próprio workflow). Você versiona os dados e as
configurações aqui no GitHub; o GitHub Actions cuida de criar e atualizar os
itens no portal — sem duplicar nada e sem passos manuais.

```mermaid
flowchart LR
    A["Commit / merge na main"] --> B["GitHub Actions"]
    B --> C["Valida o manifesto"]
    C --> D["deploy.py<br/>(ArcGIS API for Python)"]
    D --> E["Portal ArcGIS Enterprise"]
```

## Como funciona

1. Você declara **o que** publicar no arquivo [`deploy/manifest.json`](deploy/manifest.json).
2. Os arquivos (GeoJSON, CSV, shapefiles zipados, `.sd`, JSON de web maps...)
   ficam versionados na pasta [`content/`](content/).
3. A cada push na `main`, o workflow
   [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml) valida o
   manifesto e executa [`deploy/deploy.py`](deploy/deploy.py), que conecta no
   portal e cria ou atualiza cada item.
4. **Idempotência**: cada item do manifesto tem uma `key` única, gravada como
   tag `ghdeploy-<key>` no item do portal. Nos deploys seguintes o item é
   localizado por essa tag e **atualizado** — nunca é criado em duplicidade.

Em pull requests, o workflow [`validate.yml`](.github/workflows/validate.yml)
valida tudo sem publicar nada.

## Configuração inicial (uma única vez)

### 1. Crie um usuário de deploy no portal

Recomendado: um usuário dedicado (ex.: `svc.github.deploy`) com papel de
*Publisher* (Criador/Publicador). Evite usar a conta de um administrador.
Esse usuário será o **dono** de todos os itens publicados pelo pipeline.

### 2. Cadastre os secrets no GitHub

Em **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Valor |
|---|---|
| `ARCGIS_URL` | URL do portal, ex.: `https://portal.orgao.gov.br/portal` |
| `ARCGIS_USERNAME` | usuário de deploy |
| `ARCGIS_PASSWORD` | senha do usuário de deploy |

Se o portal usa **certificado autoassinado**, crie também uma *variable*
(aba **Variables**, não Secret) chamada `ARCGIS_VERIFY_SSL` com o valor
`false`. **Atenção**: isso desativa a verificação do certificado e deixa a
conexão sujeita a interceptação — prefira instalar a cadeia de certificados
do órgão no runner (self-hosted) e use `false` apenas como último recurso.

> O workflow usa o *environment* `arcgis` (criado automaticamente na primeira
> execução). Recomendado: em **Settings → Environments → arcgis**, cadastre
> os secrets dentro do environment e adicione proteções — restrinja os
> *deployment branches* à `main` (impede deploy manual a partir de outras
> branches) e, se quiser, exija aprovação manual antes de cada deploy.

### 3. Portal acessível só na rede interna?

Os runners do GitHub rodam na internet. Se o seu portal **não** é acessível
externamente, registre um [runner self-hosted](https://docs.github.com/pt/actions/hosting-your-own-runners)
em uma máquina da rede que enxerga o portal e, no `deploy.yml`, troque:

```yaml
runs-on: ubuntu-latest
```

por:

```yaml
runs-on: [self-hosted, linux]
```

(a linha já está indicada em comentário no próprio workflow).

### 4. Pronto

Faça um commit na `main` (ou rode o workflow manualmente em
**Actions → Deploy para o ArcGIS Enterprise → Run workflow**). O resumo do
deploy aparece na página da execução, com link para cada item publicado.

## O manifesto (`deploy/manifest.json`)

```json
{
  "default_folder": "GitHub Deploy",
  "items": [
    {
      "key": "minha-camada",
      "action": "publish_data",
      "title": "Minha Camada",
      "source": "content/data/minha_camada.geojson",
      "sharing": "org"
    }
  ]
}
```

### Campos de cada item

| Campo | Obrigatório | Descrição |
|---|---|---|
| `key` | sim | Identificador único e estável: começa com letra minúscula ou número, contém apenas minúsculas, números, `-` e `_`, máx. 64 caracteres. **Não mude depois do primeiro deploy** — é ela que liga a entrada do manifesto ao item do portal. |
| `action` | sim | `upload_file`, `publish_data`, `publish_sd` ou `update_item_json` (veja abaixo). |
| `title` | sim | Título do item no portal. |
| `source` | sim | Caminho do arquivo no repositório (relativo à raiz). |
| `folder` | não | Pasta do portal (padrão: `default_folder`). Vale apenas na criação. |
| `item_type` | p/ algumas ações | Tipo do item no portal. Obrigatório em `upload_file` e `update_item_json` (ex.: `Web Map`, `Dashboard`, `PDF`). |
| `file_type` | p/ `publish_data` | Tipo do dado quando a extensão não permite inferir: `Shapefile` ou `File Geodatabase` (arquivos `.zip`). `GeoJson` e `CSV` são inferidos. |
| `snippet` | não | Resumo do item. |
| `description` | não | Descrição completa (aceita HTML). |
| `tags` | não | Lista de tags (a tag `ghdeploy-<key>` é adicionada automaticamente). |
| `sharing` | não | `private` (padrão), `org` ou `public`. |
| `groups` | não | Lista de nomes de grupos do portal para compartilhar o item. O compartilhamento é **aditivo**: remover um grupo da lista não desfaz o compartilhamento já feito no portal (desfaça manualmente, se precisar). |
| `publish_parameters` | não | Somente para `publish_data`: parâmetros de publicação repassados ao portal (avançado). Valem apenas na **primeira** publicação — nas atualizações a API reconstrói os parâmetros para preservar o serviço existente. |

### Ações disponíveis

#### `publish_data` — publicar/atualizar uma Hosted Feature Layer

Envia o arquivo de dados e publica uma feature layer hospedada. Nos deploys
seguintes, o dado é atualizado e o serviço é **sobrescrito** (o ID do item e
as URLs do serviço são preservados — mapas que usam a camada continuam
funcionando).

Formatos: `.geojson`, `.csv` (o portal detecta as colunas de coordenadas
automaticamente), shapefile zipado (`file_type: "Shapefile"`) e file
geodatabase zipado (`file_type: "File Geodatabase"`).

O nome interno do serviço (o que aparece na URL `.../rest/services/<nome>/FeatureServer`)
é definido na primeira publicação e preservado nas seguintes — o `title`
pode ser alterado à vontade.

```json
{
  "key": "hidrantes",
  "action": "publish_data",
  "title": "Hidrantes",
  "source": "content/data/hidrantes.geojson",
  "sharing": "org",
  "groups": ["Operações"]
}
```

#### `publish_sd` — publicar um Service Definition (.sd)

Para serviços criados no ArcGIS Pro (*Share as web layer* → salvar o `.sd`).
Commit do `.sd` no repositório e o pipeline publica/sobrescreve o serviço.

```json
{
  "key": "areas-risco",
  "action": "publish_sd",
  "title": "Áreas de Risco",
  "source": "content/services/areas_risco.sd"
}
```

#### `update_item_json` — web maps, dashboards e apps

Cria/atualiza um item cujo conteúdo é um JSON (o formato que o portal usa
internamente). Útil para versionar web maps e dashboards como código.

```json
{
  "key": "mapa-operacional",
  "action": "update_item_json",
  "item_type": "Web Map",
  "title": "Mapa Operacional",
  "source": "content/webmaps/mapa_operacional.json"
}
```

> Dica: para obter o JSON de um web map existente, abra
> `https://SEU-PORTAL/portal/sharing/rest/content/items/<ID_DO_ITEM>/data?f=json`.

#### `upload_file` — qualquer arquivo como item do portal

```json
{
  "key": "manual-operacoes",
  "action": "upload_file",
  "item_type": "PDF",
  "title": "Manual de Operações",
  "source": "content/docs/manual.pdf"
}
```

## Execução manual, simulação e filtro

Na aba **Actions → Deploy para o ArcGIS Enterprise → Run workflow** você pode:

- **Simulação (dry run)**: mostra o que seria criado/atualizado sem alterar o
  portal.
- **Publicar somente algumas chaves**: informe as `key`s separadas por
  vírgula (ex.: `hidrantes,mapa-operacional`).

Também dá para rodar localmente:

```bash
pip install -r deploy/requirements.txt
export ARCGIS_URL="https://portal.orgao.gov.br/portal"
export ARCGIS_USERNAME="svc.github.deploy"
export ARCGIS_PASSWORD="********"
python deploy/deploy.py --dry-run          # simulação
python deploy/deploy.py --only hidrantes   # apenas um item
python deploy/deploy.py                    # deploy completo
```

(Há também `--manifest caminho/para/outro_manifest.json` para usar um
manifesto alternativo.)

## Fluxo de trabalho recomendado

1. Crie uma branch e altere os dados em `content/` e/ou o `manifest.json`.
2. Abra um pull request — a validação roda automaticamente, sem publicar nada.
3. Faça o merge na `main` — o deploy acontece sozinho.
4. Confira o resumo na página da execução do Actions (tabela com link para
   cada item do portal).

## Itens de exemplo

O manifesto vem com dois itens de exemplo (`exemplo-unidades` e
`exemplo-webmap`, ambos privados) para você validar o pipeline de ponta a
ponta na primeira execução. Depois de confirmar que tudo funciona, basta
remover as duas entradas do `manifest.json` e os arquivos correspondentes em
`content/` (os itens já criados podem ser excluídos manualmente no portal).

## Solução de problemas

| Sintoma | Causa provável / solução |
|---|---|
| `SSLError` / `certificate verify failed` | Portal com certificado autoassinado. Crie a variable `ARCGIS_VERIFY_SSL = false` (ou instale a cadeia de certificados no runner self-hosted). |
| Timeout ao conectar | O runner não alcança o portal. Portal em rede interna exige runner self-hosted (seção 3 acima). |
| `Unable to generate token` / `Invalid username or password` | Confira os secrets. Se o portal usa login corporativo (LDAP/AD), use `DOMINIO\usuario` ou o formato aceito pelo endpoint `generateToken`. Senhas expiram — prefira uma conta de serviço com senha sem expiração. |
| `User does not have permissions to publish` | O usuário de deploy precisa de papel *Publisher* ou superior. |
| Serviço existe mas o deploy falha pedindo o item fonte | Alguém apagou o item de dados fonte no portal, mas o serviço ficou. Apague o serviço no portal e rode o deploy de novo (ele recria tudo). |
| Item duplicado no portal | A `key` foi renomeada no manifesto (o pipeline perde o vínculo). Apague o item antigo no portal ou restaure a `key` original. |
| CSV publicado sem geometria | Informe `publish_parameters` com os campos de coordenadas, ex.: `{"locationType": "coordinates", "latitudeFieldName": "lat", "longitudeFieldName": "lon", "name": "minha_tabela"}`. |

## Estrutura do repositório

```
├── .github/workflows/
│   ├── deploy.yml        # deploy automático (push na main + execução manual)
│   └── validate.yml      # validação em pull requests
├── content/              # conteúdo versionado (dados, web maps, .sd, docs)
│   ├── data/
│   └── webmaps/
├── deploy/
│   ├── deploy.py         # motor do deploy (ArcGIS API for Python)
│   ├── validate_manifest.py
│   ├── manifest.json     # o que publicar no portal
│   └── requirements.txt
└── README.md
```
