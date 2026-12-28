# Estante — Plataforma do Autor

Autor cria conta e publica sozinho, igual à UICLAP: cadastro/login, painel,
upload de capa + PDF, preço com ganho fixo de **R$ 6,00/venda**, livro entra
no catálogo. Banco SQLite. Só biblioteca padrão do Python — zero dependências.

> **Estado: pacote pronto para o Render, ainda NÃO publicado.**
> Nenhum deploy foi feito; os passos abaixo são para quando o Nando autorizar.

## Rodar local

```bash
cd ~/workspace/loja-estante/plataforma-autor
python3 app.py
# http://localhost:8765   (health check: http://localhost:8765/healthz)
```

Fluxo testado de ponta a ponta em 2026-12-27: cadastrar → painel →
publicar (capa+PDF) → livro aparece no catálogo. PDF fica em
`uploads/pdfs/` (não é servido publicamente); só a capa é pública.

## Publicar no Render (plano free, sem cartão)

O repositório precisa conter esta pasta. Duas opções:

- **Repo só desta pasta** (recomendado): criar repo novo no GitHub do Nando
  (ex.: `estante-autor`) com o conteúdo de `plataforma-autor/` na raiz.
- **Repo maior**: usar o repo existente e definir o *Root Directory* do
  serviço como `loja-estante/plataforma-autor`.

### Opção A — Blueprint (usa o `render.yaml` daqui)

1. Render → **New → Blueprint** → conectar o repositório.
2. Conferir: serviço `estante-autor`, plano **Free**.
3. **Apply** → aguardar o deploy → abrir a URL `*.onrender.com`.

### Opção B — Manual (Web Service)

1. Render → **New → Web Service** → conectar o repositório.
2. Preencher exatamente:
   - **Name:** `estante-autor`
   - **Runtime/Language:** Python 3
   - **Root Directory:** *(vazio, ou `loja-estante/plataforma-autor` se o repo for maior)*
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python app.py`
   - **Instance Type / Plan:** **Free**
   - **Health Check Path:** `/healthz`
3. **Create Web Service** → aguardar → abrir a URL `*.onrender.com`.

Não precisa definir `PORT`: o Render injeta a variável e o `app.py` já lê.
`PYTHON_VERSION` está fixado em `3.12.3` (`.python-version` + `render.yaml`).

### Depois do primeiro deploy

1. Testar na URL pública: criar conta de teste → publicar livro de teste →
   conferir no catálogo → apagar o teste depois.
2. Domínio: apontar `autor.converterfoto.com.br` (CNAME) para o serviço no
   Render; a loja atual no GitHub Pages não muda nada.
3. Linkar a página do autor da loja (`autor.html`) para esse subdomínio.

## ⚠️ Limites do plano free (ler antes de abrir ao público)

- **Disco efêmero:** no free, o sistema de arquivos zera a cada deploy e
  restart. O banco SQLite (`estante.db`) e os uploads (capas/PDFs) **se
  perdem**. Serve para demonstrar/testar, **não** para autores de verdade.
  - Correção definitiva (grátis): migrar banco + uploads para o Supabase
    (Postgres + Storage) mantendo este front, ou anexar Persistent Disk no
    Render (pago) e definir `DATA_DIR=/var/data` — o `app.py` já suporta.
- **Sleep:** serviço free dorme após ~15 min sem acesso; a primeira visita
  demora ~30–60s para acordar.
- **Antes de abrir ao público:** aprovação manual (`em_analise` + tela
  admin; hoje o livro entra direto como `publicado`), entrega do PDF só
  após Pix confirmado, limite de tamanho de upload, recuperação de senha,
  backup do banco.

## Arquivos do pacote

| Arquivo | Para quê |
|---|---|
| `app.py` | Aplicação inteira (rotas, login, upload, catálogo, `/healthz`) |
| `requirements.txt` | Vazio de propósito — zero dependências; só p/ o build do Render |
| `render.yaml` | Blueprint: serviço, comandos, plano free, health check |
| `.python-version` | Python 3.12.3 |
| `.gitignore` | Banco e uploads fora do Git |
| `uploads/capas/` · `uploads/pdfs/` | Capas públicas · PDFs privados (criados ao rodar) |
| `estante.db` | Banco SQLite (criado ao rodar; nunca versionar) |

## Comandos (resumo)

- **Build:** `pip install -r requirements.txt`
- **Start:** `python app.py`
