# Integração ArcGIS

Aplicação web de integração com ArcGIS, hospedada no **Firebase Hosting** com **deploy automático via GitHub Actions**: todo push na branch `main` publica o site automaticamente.

## Como funciona o deploy automático

| Evento no GitHub | O que acontece |
|---|---|
| Push na branch `main` | O site em `public/` é publicado no canal **live** do Firebase Hosting |
| Pull Request aberto | Um **link de preview** temporário é gerado e comentado no PR |

Os workflows estão em `.github/workflows/`:

- `firebase-hosting-merge.yml` — deploy de produção (push na `main`)
- `firebase-hosting-pull-request.yml` — preview de Pull Requests

## Configuração inicial (fazer uma única vez)

### 1. Criar/identificar o projeto no Firebase

1. Acesse o [Console do Firebase](https://console.firebase.google.com/) e crie um projeto (ou use um existente).
2. No menu lateral, ative o **Hosting** (Build → Hosting → Começar).
3. Anote o **ID do projeto** (visível em ⚙️ Configurações do projeto → ID do projeto).

### 2. Colocar o ID do projeto no repositório

Edite o arquivo [`.firebaserc`](.firebaserc) e troque `SEU-PROJETO-FIREBASE` pelo ID real do projeto:

```json
{
  "projects": {
    "default": "id-do-seu-projeto"
  }
}
```

### 3. Criar a chave da conta de serviço (credencial de deploy)

O GitHub Actions precisa de uma credencial para publicar no Firebase:

1. No Console do Firebase: ⚙️ **Configurações do projeto** → aba **Contas de serviço** → botão **Gerar nova chave privada**.
2. Será baixado um arquivo `.json`. **Não commite esse arquivo no repositório!**

> Alternativa via terminal (gera tudo automaticamente, inclusive o secret):
> ```bash
> npm install -g firebase-tools
> firebase login
> firebase init hosting:github
> ```

### 4. Cadastrar o secret no GitHub

1. No GitHub, abra o repositório → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
2. Nome do secret: `FIREBASE_SERVICE_ACCOUNT`
3. Valor: **todo o conteúdo** do arquivo `.json` baixado no passo 3 (copie e cole o JSON inteiro).

### 5. Pronto — testar

Faça qualquer alteração (por exemplo em `public/index.html`), commit e push na `main`:

```bash
git add .
git commit -m "Testando deploy automático"
git push origin main
```

Acompanhe em **Actions** (aba do repositório no GitHub). Ao terminar, o site estará no ar em:

```
https://ID-DO-PROJETO.web.app
```

## Estrutura do projeto

```
├── .github/workflows/   # Workflows de deploy automático (GitHub Actions)
├── public/              # Arquivos do site publicados no Firebase Hosting
│   ├── index.html       # Página principal (mapa ArcGIS)
│   └── 404.html         # Página de erro
├── firebase.json        # Configuração do Firebase Hosting
├── .firebaserc          # ID do projeto Firebase
└── README.md
```

## Desenvolvimento local (opcional)

```bash
npm install -g firebase-tools
firebase login
firebase serve          # abre o site em http://localhost:5000
```

## Solução de problemas

- **Workflow falha com erro de autenticação** → confira se o secret `FIREBASE_SERVICE_ACCOUNT` existe e contém o JSON completo da conta de serviço.
- **Erro "Invalid project id" / projeto não encontrado** → confira o ID em `.firebaserc` (passo 2).
- **Push não dispara o deploy** → o deploy de produção só roda na branch `main`. Também é possível disparar manualmente em Actions → *Deploy no Firebase Hosting* → **Run workflow**.
