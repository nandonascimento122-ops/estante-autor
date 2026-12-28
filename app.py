#!/usr/bin/env python3
"""Estante Plataforma do Autor — MVP funcional, só biblioteca padrão do Python.
Cadastro/login, painel, upload capa+PDF, preço/ganho, catálogo público.
Banco: SQLite (estante.db).
Local:  python3 app.py            -> http://localhost:8765
Render: start command `python app.py`; a porta vem da variável PORT.
Dados:  DATA_DIR (opcional) aponta banco+uploads para um disco persistente.
"""
import sqlite3, hashlib, secrets, os, html, urllib.parse, re, json, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie

BASE = os.path.dirname(os.path.abspath(__file__))
# No Render, defina DATA_DIR=/var/data (disco persistente) para banco e
# uploads sobreviverem a deploys/reinícios. Sem DATA_DIR, usa a pasta do app
# (local) — no plano free do Render esse disco é efêmero e zera no restart.
DATA = os.environ.get("DATA_DIR") or BASE
DB = os.path.join(DATA, "estante.db")
UP = os.path.join(DATA, "uploads")
GANHO = 6.00
PRECO_MIN = 9.90

DATABASE_URL = os.environ.get("DATABASE_URL", "")
PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))

class Conn:
    """Mesma interface para SQLite (local) e Postgres/Neon (produção permanente)."""
    def __init__(self):
        if PG:
            import psycopg
            from psycopg.rows import dict_row
            self.c = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        else:
            self.c = sqlite3.connect(DB); self.c.row_factory = sqlite3.Row
    def execute(self, sql, args=()):
        if PG: sql = sql.replace("?", "%s")
        return self.c.execute(sql, args)
    def executescript(self, sql):
        for stmt in sql.split(";"):
            if stmt.strip(): self.execute(stmt)
    def commit(self): self.c.commit()
    def close(self): self.c.close()

def db(): return Conn()

def getv(row,k):
    try: return row[k]
    except Exception: return None

def blob(v):
    return bytes(v) if v is not None else None

def init():
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(os.path.join(UP, "capas"), exist_ok=True)
    os.makedirs(os.path.join(UP, "pdfs"), exist_ok=True)
    os.makedirs(os.path.join(UP, "previas"), exist_ok=True)
    c = db()
    idpk = "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY"
    bytet = "BYTEA" if PG else "BLOB"
    c.executescript(f"""
    CREATE TABLE IF NOT EXISTS autores(id {idpk}, nome TEXT, email TEXT UNIQUE,
      senha TEXT, pix TEXT, recuperacao TEXT, criado TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS sessoes(token TEXT PRIMARY KEY, autor_id INTEGER);
    CREATE TABLE IF NOT EXISTS livros(id {idpk}, autor_id INTEGER, titulo TEXT,
      genero TEXT, faixa TEXT, sinopse TEXT, preco REAL, capa TEXT, pdf TEXT, previa TEXT,
      capa_bytes {bytet}, pdf_bytes {bytet}, previa_bytes {bytet},
      status TEXT DEFAULT 'em_analise', criado TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS vendas(id {idpk}, livro_id INTEGER, valor REAL,
      ganho REAL, email TEXT, status TEXT DEFAULT 'pendente', pagamento_id TEXT,
      token TEXT, criado TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    if not PG:
        cols=[r[1] for r in c.execute("PRAGMA table_info(livros)")]
        for col,typ in [("previa","TEXT"),("capa_bytes","BLOB"),("pdf_bytes","BLOB"),("previa_bytes","BLOB")]:
            if col not in cols: c.execute(f"ALTER TABLE livros ADD COLUMN {col} {typ}")
        acols=[r[1] for r in c.execute("PRAGMA table_info(autores)")]
        if "recuperacao" not in acols: c.execute("ALTER TABLE autores ADD COLUMN recuperacao TEXT")
        vcols=[r[1] for r in c.execute("PRAGMA table_info(vendas)")]
        for col in ["email","status","pagamento_id","token"]:
            if col not in vcols: c.execute(f"ALTER TABLE vendas ADD COLUMN {col} TEXT")
    else:
        for col in ["previa TEXT","capa_bytes BYTEA","pdf_bytes BYTEA","previa_bytes BYTEA"]:
            c.execute(f"ALTER TABLE livros ADD COLUMN IF NOT EXISTS {col}")
        for col in ["email TEXT","status TEXT DEFAULT 'pendente'","pagamento_id TEXT","token TEXT"]:
            c.execute(f"ALTER TABLE vendas ADD COLUMN IF NOT EXISTS {col}")
        c.execute("ALTER TABLE autores ADD COLUMN IF NOT EXISTS recuperacao TEXT")
    c.commit(); c.close()

def hash_senha(s, salt=None):
    salt = salt or secrets.token_hex(8)
    return salt + "$" + hashlib.sha256((salt + s).encode()).hexdigest()

def confere(s, guardada):
    salt = guardada.split("$")[0]
    return secrets.compare_digest(hash_senha(s, salt), guardada)

CSS = """body{font-family:system-ui,sans-serif;background:#eef2f0;color:#14213d;margin:0}
header{background:#14213d;color:#fff;padding:14px 20px;display:flex;gap:16px;align-items:center}
header a{color:#f2a900;text-decoration:none;font-weight:700}
main{max-width:900px;margin:24px auto;padding:0 16px}
.card{background:#fff;border-radius:14px;padding:18px;margin:14px 0;box-shadow:0 2px 10px #0001}
input,select,textarea{width:100%;padding:10px;margin:6px 0 12px;border:1px solid #ccc;border-radius:8px}
button{background:#f2a900;border:0;padding:12px 20px;border-radius:10px;font-weight:800;cursor:pointer}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:16px}
.grid img{width:100%;aspect-ratio:2/3;object-fit:cover;border-radius:10px;background:#ddd}
.erro{color:#b4453a;font-weight:700}.ok{color:#0f766e;font-weight:700}"""

def pagina(titulo, corpo, autor=None):
    nav = '<a href="https://converterfoto.com.br/">← Voltar para a loja</a> <a href="/">Estante Autor</a> <a href="/catalogo">Catálogo</a>'
    nav += ' <a href="/painel">Meu painel</a> <a href="/sair">Sair</a>' if autor else \
           ' <a href="/entrar">Entrar</a> <a href="/cadastrar">Criar conta</a>'
    return f"<!DOCTYPE html><html lang=pt-BR><head><meta charset=utf-8>" \
           f"<meta name=viewport content='width=device-width,initial-scale=1'>" \
           f"<title>{html.escape(titulo)} — Estante</title><style>{CSS}</style></head>" \
           f"<body><header>{nav}</header><main>{corpo}</main></body></html>".encode()

def parse_multipart(body, ctype):
    boundary = ctype.split("boundary=")[-1].strip().encode()
    campos, arquivos = {}, {}
    for parte in body.split(b"--" + boundary):
        if b"\r\n\r\n" not in parte: continue
        cab, dados = parte.split(b"\r\n\r\n", 1)
        dados = dados.rstrip(b"\r\n-")
        m = re.search(rb'name="([^"]+)"', cab)
        if not m: continue
        nome = m.group(1).decode()
        f = re.search(rb'filename="([^"]*)"', cab)
        if f and f.group(1):
            arquivos[nome] = (f.group(1).decode(), dados)
        else:
            campos[nome] = dados.decode(errors="ignore")
    return campos, arquivos


def gera_previa(pdf_bytes, nome):
    """Prévia pública: primeiras 5 páginas do PDF. Retorna (nome, bytes) ou (None,None)."""
    try:
        import io
        from pypdf import PdfReader, PdfWriter
        r=PdfReader(io.BytesIO(pdf_bytes)); w=PdfWriter()
        for pg in r.pages[:5]: w.add_page(pg)
        buf=io.BytesIO(); w.write(buf); data=buf.getvalue()
        with open(os.path.join(UP,"previas",nome),"wb") as f: f.write(data)
        return nome, data
    except Exception:
        return None, None


MP_TOKEN = os.environ.get("MP_ACCESS_TOKEN", "")
def mp_api(method, path, body=None):
    req = urllib.request.Request("https://api.mercadopago.com" + path,
        data=json.dumps(body).encode() if body else None, method=method,
        headers={"Authorization": "Bearer " + MP_TOKEN, "Content-Type": "application/json",
                 "X-Idempotency-Key": secrets.token_hex(16)})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def autor(self):
        ck = SimpleCookie(self.headers.get("Cookie", ""))
        if "sessao" not in ck: return None
        c = db(); r = c.execute("SELECT a.* FROM sessoes s JOIN autores a ON a.id=s.autor_id "
                                 "WHERE s.token=?", (ck["sessao"].value,)).fetchone(); c.close()
        return r
    def send_html(self, b, code=200, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or []): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def redir(self, url, extra=None):
        self.send_html(b"", 302, [("Location", url)] + (extra or []))
    def form(self):
        n = int(self.headers.get("Content-Length", 0)); body = self.rfile.read(n); self._raw = body
        ct = self.headers.get("Content-Type", "")
        if "multipart" in ct: return parse_multipart(body, ct)
        return dict(urllib.parse.parse_qsl(body.decode())), {}

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p == "/healthz":  # health check do Render
            self.send_response(200); self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "2")
            self.end_headers(); return self.wfile.write(b"ok")
        a = self.autor()
        if p == "/":
            return self.send_html(pagina("Publique seu livro",
                "<h1>Publique seu livro na Estante</h1><div class=card>"
                "<p>Crie sua conta, envie capa e PDF, escolha o preço e seu livro entra no catálogo.</p>"
                f"<p>Você ganha <b>R$ {GANHO:.2f} por venda</b>, pago por Pix. Sem taxa, sem exclusividade.</p>"
                "<p><a href=/cadastrar><button>Criar conta grátis</button></a></p></div>", a))
        if p == "/cadastrar":
            return self.send_html(pagina("Criar conta",
                "<h1>Criar conta de autor</h1><form method=post class=card>"
                "Nome<input name=nome required>E-mail<input name=email type=email required>"
                "Senha<input name=senha type=password required minlength=6>"
                "Chave Pix (para receber)<input name=pix required>"
                "<button>Criar conta</button></form>", a))
        if p == "/entrar":
            return self.send_html(pagina("Entrar",
                "<h1>Entrar</h1><form method=post class=card>"
                "E-mail<input name=email type=email required>"
                "Senha<input name=senha type=password required>"
                "<button>Entrar</button><p><a href=/recuperar>Esqueci minha senha</a></p></form>", a))
        if p == "/recuperar":
            return self.send_html(pagina("Recuperar senha",
                "<h1>Recuperar senha</h1><form method=post class=card>"
                "E-mail<input name=email type=email required>"
                "Código de recuperação (recebido ao criar conta)<input name=codigo required>"
                "Nova senha<input name=senha type=password required minlength=6>"
                "<button>Trocar senha</button>"
                "<p>Sem código? Fale com a Estante pelo WhatsApp da loja.</p></form>", a))
        if p == "/sair":
            return self.redir("/", [("Set-Cookie", "sessao=; Max-Age=0; Path=/")])
        if p == "/catalogo":
            c = db(); livros = c.execute("SELECT l.*,a.nome autor FROM livros l JOIN autores a "
                "ON a.id=l.autor_id WHERE l.status='publicado' ORDER BY l.id DESC").fetchall(); c.close()
            cards = "".join(f"<div class=card><img src='/capa/{l['id']}'>"
                f"<h3>{html.escape(l['titulo'])}</h3><p>{html.escape(l['autor'])}</p>"
                f"<p>{html.escape(l['sinopse'] or '')}</p><b>R$ {l['preco']:.2f}</b>"
                + (f"<p><a href='/previa/{l['id']}' target=_blank>Ver amostra grátis (5 páginas)</a></p>" if (l['previa'] or getv(l,'previa_bytes')) else "")
                + f"<p><a href='/comprar/{l['id']}'><button>Comprar com Pix</button></a></p></div>" for l in livros)
            return self.send_html(pagina("Catálogo",
                f"<h1>Catálogo</h1><div class=grid>{cards or '<p>Nenhum livro ainda.</p>'}</div>", a))
        if p == "/painel":
            if not a: return self.redir("/entrar")
            c = db()
            livros = c.execute("SELECT * FROM livros WHERE autor_id=? ORDER BY id DESC", (a["id"],)).fetchall()
            ganho = c.execute("SELECT COALESCE(SUM(v.ganho),0) g FROM vendas v JOIN livros l "
                              "ON l.id=v.livro_id WHERE l.autor_id=? AND v.status='pago'", (a["id"],)).fetchone()["g"]
            c.close()
            linhas = "".join(f"<div class=card><b>{html.escape(l['titulo'])}</b> — R$ {l['preco']:.2f} "
                f"(você ganha R$ {GANHO:.2f}/venda) — status: {l['status']}</div>" for l in livros)
            return self.send_html(pagina("Meu painel",
                f"<h1>Olá, {html.escape(a['nome'])}</h1>"
                f"<div class=card>Ganhos acumulados: <b>R$ {ganho:.2f}</b></div>"
                "<p><a href=/publicar><button>Publicar novo livro</button></a></p>"
                f"<h2>Meus livros</h2>{linhas or '<p>Nenhum livro ainda.</p>'}", a))
        if p == "/publicar":
            if not a: return self.redir("/entrar")
            return self.send_html(pagina("Publicar livro",
                "<h1>Publicar livro</h1><form method=post enctype=multipart/form-data class=card>"
                "Título<input name=titulo required>Gênero<input name=genero>"
                "Faixa etária<input name=faixa placeholder='ex.: 3 a 6 anos'>"
                "Sinopse<textarea name=sinopse rows=4></textarea>"
                f"Preço (mínimo R$ {PRECO_MIN:.2f})<input name=preco type=number step=0.01 min={PRECO_MIN} value=9.90 required>"
                f"<p>Você ganha <b>R$ {GANHO:.2f} por venda</b>.</p>"
                "<p>A amostra grátis das <b>primeiras 5 páginas</b> é gerada automaticamente do PDF. O PDF completo fica privado.</p>"
                "Capa (JPG/PNG)<input name=capa type=file accept='image/*' required>"
                "PDF do livro<input name=pdf type=file accept='application/pdf' required>"
                "<label><input type=checkbox name=direitos required style='width:auto'> "
                "Declaro que a obra é minha e tenho os direitos.</label><br><br>"
                "<button>Enviar para publicação</button></form>", a))
        if p.startswith("/previa/"):
            c=db(); l=c.execute("SELECT previa,previa_bytes FROM livros WHERE id=? AND status='publicado'",(p.split("/")[-1],)).fetchone(); c.close()
            if l and getv(l,"previa_bytes"):
                data=blob(l["previa_bytes"])
                self.send_response(200); self.send_header("Content-Type","application/pdf")
                self.send_header("Content-Length",str(len(data)))
                self.send_header("Content-Disposition","inline; filename=amostra-5-paginas.pdf")
                self.end_headers(); return self.wfile.write(data)
            if l and l["previa"]:
                fp=os.path.join(UP,"previas",os.path.basename(l["previa"]))
                if os.path.exists(fp):
                    data=open(fp,"rb").read()
                    self.send_response(200); self.send_header("Content-Type","application/pdf")
                    self.send_header("Content-Length",str(len(data)))
                    self.send_header("Content-Disposition","inline; filename=amostra-5-paginas.pdf")
                    self.end_headers(); return self.wfile.write(data)
            return self.send_html(pagina("404","<h1>Amostra não encontrada</h1>",a),404)
        if p.startswith("/comprar/"):
            c=db(); l=c.execute("SELECT * FROM livros WHERE id=? AND status='publicado'",(p.split("/")[-1],)).fetchone(); c.close()
            if not l: return self.send_html(pagina("404","<h1>Livro não encontrado</h1>",a),404)
            return self.send_html(pagina("Comprar",
                f"<h1>{html.escape(l['titulo'])}</h1><div class=card><b>R$ {l['preco']:.2f}</b>"
                "<p>Pagamento por Pix. Depois de pagar, você baixa o ebook aqui mesmo.</p>"
                "<form method=post>Seu nome<input name=nome required>Seu e-mail<input name=email type=email required>"
                "Seu CPF (só números)<input name=cpf inputmode=numeric required>"
                "<button>Gerar Pix</button></form></div>", a))
        if p.startswith("/pedido/"):
            token=p.split("/")[-1]
            c=db(); v=c.execute("SELECT * FROM vendas WHERE token=?",(token,)).fetchone()
            if v and v["status"]!="pago" and MP_TOKEN and getv(v,"pagamento_id"):
                try:
                    pag=mp_api("GET", f"/v1/payments/{v['pagamento_id']}")
                    if pag.get("status")=="approved":
                        c.execute("UPDATE vendas SET status='pago' WHERE token=?",(token,)); c.commit()
                        v=c.execute("SELECT * FROM vendas WHERE token=?",(token,)).fetchone()
                except Exception as e:
                    print("ERRO CONSULTA MP:", e, flush=True)
            c.close()
            if not v: return self.send_html(pagina("Pedido","<h1>Pedido não encontrado</h1>",a),404)
            if v["status"]=="pago":
                return self.send_html(pagina("Pagamento confirmado",
                    f"<h1>Pagamento confirmado!</h1><p><a href='/baixar/{token}'><button>Baixar ebook</button></a></p>",a))
            return self.send_html(pagina("Aguardando pagamento",
                "<h1>Aguardando pagamento</h1><p>Pague o Pix e recarregue esta página. O ebook só libera depois da confirmação.</p>"
                f"<p><a href='/pedido/{token}'><button>Já paguei, conferir</button></a></p>",a))
        if p.startswith("/baixar/"):
            token=p.split("/")[-1]
            c=db(); v=c.execute("SELECT v.*,l.pdf_bytes,l.titulo FROM vendas v JOIN livros l ON l.id=v.livro_id WHERE v.token=? AND v.status='pago'",(token,)).fetchone(); c.close()
            if v and getv(v,"pdf_bytes"):
                data=blob(v["pdf_bytes"])
                self.send_response(200); self.send_header("Content-Type","application/pdf")
                self.send_header("Content-Length",str(len(data)))
                self.send_header("Content-Disposition","attachment; filename=ebook.pdf")
                self.end_headers(); return self.wfile.write(data)
            return self.send_html(pagina("Aguardando pagamento","<h1>Pagamento ainda não confirmado</h1><p>Se já pagou, aguarde alguns segundos e recarregue esta página.</p>",a))
        if p.startswith("/capa/"):
            c=db(); l=c.execute("SELECT capa,capa_bytes FROM livros WHERE id=?",(p.split("/")[-1],)).fetchone(); c.close()
            if l and getv(l,"capa_bytes"):
                data=blob(l["capa_bytes"])
                self.send_response(200); self.send_header("Content-Type","image/jpeg")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers(); return self.wfile.write(data)
            if l and l["capa"]:
                fp=os.path.join(UP,"capas",os.path.basename(l["capa"]))
                if os.path.exists(fp):
                    data=open(fp,"rb").read()
                    self.send_response(200); self.send_header("Content-Type","image/jpeg")
                    self.send_header("Content-Length",str(len(data)))
                    self.end_headers(); return self.wfile.write(data)
            return self.send_html(pagina("404","<h1>Capa não encontrada</h1>",a),404)
        if p.startswith("/uploads/capas/"):
            fn = os.path.basename(p); fp = os.path.join(UP, "capas", fn)
            if os.path.exists(fp):
                data = open(fp, "rb").read()
                self.send_response(200); self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); return self.wfile.write(data)
        return self.send_html(pagina("404", "<h1>Página não encontrada</h1>", a), 404)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        campos, arquivos = self.form()
        if p == "/webhook/mercadopago":
            try:
                dados=json.loads(self._raw or b"{}")
                pid=str((dados.get("data") or {}).get("id") or "")
                if pid and MP_TOKEN:
                    pag=mp_api("GET", f"/v1/payments/{pid}")
                    if pag.get("status")=="approved":
                        c=db(); c.execute("UPDATE vendas SET status='pago' WHERE pagamento_id=?",(pid,)); c.commit(); c.close()
            except Exception:
                pass
            return self.send_html(b"ok")
        if p.startswith("/comprar/"):
            lid=p.split("/")[-1]
            c=db(); l=c.execute("SELECT * FROM livros WHERE id=? AND status='publicado'",(lid,)).fetchone(); c.close()
            if not l: return self.send_html(pagina("404","<h1>Livro não encontrado</h1>"),404)
            if not MP_TOKEN:
                return self.send_html(pagina("Comprar","<p class=erro>Pix automático ainda não ativado. Compre pelo WhatsApp da loja.</p>"))
            token=secrets.token_urlsafe(24)
            try:
                pag=mp_api("POST","/v1/payments",{
                    "transaction_amount": round(float(l["preco"]),2),
                    "description": l["titulo"], "payment_method_id": "pix",
                    "payer": {"email": campos.get("email",""),
                              "first_name": (campos.get("nome","").split() or ["Cliente"])[0],
                              "identification": {"type": "CPF",
                                  "number": "".join(ch for ch in campos.get("cpf","") if ch.isdigit())}},
                    "external_reference": token,
                    "notification_url": "https://estante-autor.onrender.com/webhook/mercadopago"})
            except Exception as e:
                detalhe = ""
                try: detalhe = e.read().decode()[:500]
                except Exception: detalhe = str(e)
                print("ERRO MERCADO PAGO:", detalhe, flush=True)
                return self.send_html(pagina("Erro","<p class=erro>Não consegui gerar o Pix agora. Confira nome, e-mail e CPF e tente de novo.</p>"))
            pid=str(pag.get("id",""))
            c=db(); c.execute("INSERT INTO vendas(livro_id,valor,ganho,email,status,pagamento_id,token) VALUES(?,?,?,?,?,?,?)",
                (l["id"], float(l["preco"]), GANHO, campos.get("email",""), "pendente", pid, token)); c.commit(); c.close()
            tx=((pag.get("point_of_interaction") or {}).get("transaction_data") or {})
            qr=tx.get("qr_code",""); img=tx.get("qr_code_base64","")
            corpo=f"<h1>Pague com Pix</h1><div class=card><b>R$ {l['preco']:.2f}</b>"
            if qr:
                try:
                    import segno, io as _io
                    buf=_io.BytesIO(); segno.make(qr).save(buf, kind="svg", scale=6)
                    import base64 as _b64
                    img_svg=_b64.b64encode(buf.getvalue()).decode()
                    corpo+=f"<p><img alt='QR Pix' style='width:280px;max-width:100%;background:#fff' src='data:image/svg+xml;base64,{img_svg}'></p>"
                except Exception as e:
                    print("ERRO QR:", e, flush=True)

            corpo+=f"<p>Copia e cola:</p><textarea rows=4 readonly>{html.escape(qr)}</textarea>"
            corpo+=f"<p>Depois de pagar, <a href='/pedido/{token}'>clique aqui para liberar o ebook</a>. Guarde este link.</p></div>"
            return self.send_html(pagina("Pague com Pix", corpo))
        if p == "/cadastrar":
            c = db()
            codigo = secrets.token_hex(4).upper()
            try:
                if PG:
                    aid = c.execute("INSERT INTO autores(nome,email,senha,pix,recuperacao) VALUES(?,?,?,?,?) RETURNING id",
                        (campos["nome"], campos["email"].lower(), hash_senha(campos["senha"]), campos["pix"], hash_senha(codigo))).fetchone()["id"]
                else:
                    cur = c.execute("INSERT INTO autores(nome,email,senha,pix,recuperacao) VALUES(?,?,?,?,?)",
                        (campos["nome"], campos["email"].lower(), hash_senha(campos["senha"]), campos["pix"], hash_senha(codigo)))
                    aid = cur.lastrowid
                c.commit()
            except Exception:
                return self.send_html(pagina("Erro", "<p class=erro>E-mail já cadastrado.</p>"))
            finally: c.close()
            token_s = secrets.token_urlsafe(24)
            c = db(); c.execute("INSERT INTO sessoes(token,autor_id) VALUES(?,?)", (token_s, aid)); c.commit(); c.close()
            corpo = pagina("Conta criada",
                "<h1>Conta criada!</h1><div class=card>"
                "<p><b>Guarde seu código de recuperação:</b></p>"
                f"<p style='font-size:28px;font-weight:800'>{codigo}</p>"
                "<p>Se esquecer a senha, use esse código em Esqueci minha senha.</p>"
                "<p><a href=/painel><button>Ir para meu painel</button></a></p></div>")
            data = corpo if isinstance(corpo, bytes) else corpo.encode()
            self.send_response(200); self.send_header("Content-Type","text/html;charset=utf-8")
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Set-Cookie", f"sessao={token_s}; Path=/; HttpOnly")
            self.end_headers(); return self.wfile.write(data)
        if p == "/recuperar":
            c = db(); a = c.execute("SELECT * FROM autores WHERE email=?",
                                    (campos["email"].lower(),)).fetchone()
            if a and getv(a,"recuperacao") and confere("".join(ch for ch in campos["codigo"].upper() if ch.isalnum()), a["recuperacao"]):
                novo = secrets.token_hex(4).upper()
                c.execute("UPDATE autores SET senha=?, recuperacao=? WHERE id=?",
                          (hash_senha(campos["senha"]), hash_senha(novo), a["id"])); c.commit(); c.close()
                return self.send_html(pagina("Senha trocada",
                    "<h1>Senha trocada!</h1><div class=card><p>Novo código de recuperação:</p>"
                    f"<p style='font-size:28px;font-weight:800'>{novo}</p>"
                    "<p><a href=/entrar><button>Entrar</button></a></p></div>"))
            c.close()
            return self.send_html(pagina("Recuperar", "<p class=erro>E-mail ou código incorretos.</p>"))
        if p == "/entrar":
            c = db(); a = c.execute("SELECT * FROM autores WHERE email=?",
                                    (campos["email"].lower(),)).fetchone(); c.close()
            if a and confere(campos["senha"], a["senha"]): return self._sessao(a["id"])
            return self.send_html(pagina("Entrar", "<p class=erro>E-mail ou senha incorretos.</p>"))
        if p == "/publicar":
            a = self.autor()
            if not a: return self.redir("/entrar")
            preco = float(campos.get("preco", 0))
            if preco < PRECO_MIN:
                return self.send_html(pagina("Erro", f"<p class=erro>Preço mínimo R$ {PRECO_MIN:.2f}.</p>", a))
            capa_nome = secrets.token_hex(8) + ".jpg"
            pdf_nome = secrets.token_hex(8) + ".pdf"
            open(os.path.join(UP, "capas", capa_nome), "wb").write(arquivos["capa"][1])
            open(os.path.join(UP, "pdfs", pdf_nome), "wb").write(arquivos["pdf"][1])
            previa_nome, previa_bytes = gera_previa(arquivos["pdf"][1], secrets.token_hex(8) + "-amostra.pdf")
            c = db()
            c.execute("INSERT INTO livros(autor_id,titulo,genero,faixa,sinopse,preco,capa,pdf,previa,capa_bytes,pdf_bytes,previa_bytes,status) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'publicado')",
                      (a["id"], campos["titulo"], campos.get("genero"), campos.get("faixa"),
                       campos.get("sinopse"), preco, capa_nome, pdf_nome, previa_nome,
                       arquivos["capa"][1], arquivos["pdf"][1], previa_bytes))
            c.commit(); c.close()
            return self.redir("/catalogo")
        return self.send_html(pagina("404", "<h1>Não encontrado</h1>"), 404)

    def _sessao(self, aid):
        token = secrets.token_urlsafe(32)
        c = db(); c.execute("INSERT INTO sessoes VALUES(?,?)", (token, aid)); c.commit(); c.close()
        return self.redir("/painel", [("Set-Cookie", f"sessao={token}; Path=/; HttpOnly")])

if __name__ == "__main__":
    init()
    # Render injeta PORT; local cai para 8765. Bind 0.0.0.0 é obrigatório lá.
    port = int(os.environ.get("PORT", "8765"))
    print(f"Estante Plataforma do Autor em http://0.0.0.0:{port} (dados em {DATA})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
