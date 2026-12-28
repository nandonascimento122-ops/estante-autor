#!/usr/bin/env python3
"""Estante Plataforma do Autor — MVP funcional, só biblioteca padrão do Python.
Cadastro/login, painel, upload capa+PDF, preço/ganho, catálogo público.
Banco: SQLite (estante.db).
Local:  python3 app.py            -> http://localhost:8765
Render: start command `python app.py`; a porta vem da variável PORT.
Dados:  DATA_DIR (opcional) aponta banco+uploads para um disco persistente.
"""
import sqlite3, hashlib, secrets, os, html, urllib.parse, re, json, urllib.request, threading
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
SAQUE_MIN = 30.00
GENEROS = ["Infantil", "Romance", "Suspense", "Terror", "Ficção científica",
           "Fantasia", "Aventura", "Autoajuda", "Poesia", "Crônicas", "Humor",
           "Esporte", "Música", "Educação", "Religião", "Negócios", "História",
           "Biografia", "Outros"]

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
    def rollback(self):
        try: self.c.rollback()
        except Exception: pass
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
      capa_bytes {bytet}, pdf_bytes {bytet}, previa_bytes {bytet}, store_id INTEGER,
      arquivo_tipo TEXT DEFAULT 'pdf', amostra_url TEXT, entrega_store_ids TEXT, ganho_venda REAL,
      status TEXT DEFAULT 'em_analise', criado TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS vendas(id {idpk}, livro_id INTEGER, valor REAL,
      ganho REAL, email TEXT, status TEXT DEFAULT 'pendente', pagamento_id TEXT,
      token TEXT, itens TEXT, criado TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS saques(id {idpk}, autor_id INTEGER, valor REAL,
      pix TEXT, status TEXT DEFAULT 'pendente', criado TEXT DEFAULT CURRENT_TIMESTAMP,
      pago_em TEXT);
    CREATE TABLE IF NOT EXISTS visitas(id {idpk}, pagina TEXT,
      visitante_hash TEXT, criado TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    if not PG:
        cols=[r[1] for r in c.execute("PRAGMA table_info(livros)")]
        for col,typ in [("previa","TEXT"),("capa_bytes","BLOB"),("pdf_bytes","BLOB"),("previa_bytes","BLOB"),
                        ("store_id","INTEGER"),("arquivo_tipo","TEXT"),("amostra_url","TEXT"),
                        ("entrega_store_ids","TEXT"),("ganho_venda","REAL")]:
            if col not in cols: c.execute(f"ALTER TABLE livros ADD COLUMN {col} {typ}")
        acols=[r[1] for r in c.execute("PRAGMA table_info(autores)")]
        if "recuperacao" not in acols: c.execute("ALTER TABLE autores ADD COLUMN recuperacao TEXT")
        vcols=[r[1] for r in c.execute("PRAGMA table_info(vendas)")]
        for col in ["email","status","pagamento_id","token","itens"]:
            if col not in vcols: c.execute(f"ALTER TABLE vendas ADD COLUMN {col} TEXT")
    else:
        for col in ["previa TEXT","capa_bytes BYTEA","pdf_bytes BYTEA","previa_bytes BYTEA",
                    "store_id INTEGER","arquivo_tipo TEXT DEFAULT 'pdf'","amostra_url TEXT",
                    "entrega_store_ids TEXT","ganho_venda REAL"]:
            c.execute(f"ALTER TABLE livros ADD COLUMN IF NOT EXISTS {col}")
        for col in ["email TEXT","status TEXT DEFAULT 'pendente'","pagamento_id TEXT","token TEXT","itens TEXT"]:
            c.execute(f"ALTER TABLE vendas ADD COLUMN IF NOT EXISTS {col}")
        c.execute("ALTER TABLE autores ADD COLUMN IF NOT EXISTS recuperacao TEXT")
    try: c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_livros_store_id ON livros(store_id)")
    except Exception: pass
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

def admin_emails():
    return {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}

def is_admin(autor):
    return bool(autor) and (getv(autor, "email") or "").strip().lower() in admin_emails()

def brl(v):
    return "R$ " + f"{float(v or 0):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

# --- Tradução PT/EN/ES da interface (?lang=en|es ou cookie estante_lang) ---
# Títulos/sinopses dos livros permanecem no original.
_LOCAL = threading.local()
TRADUCOES = {
 "voltar_loja": ("← Voltar para a loja", "← Back to the store", "← Volver a la tienda"),
 "catalogo": ("Catálogo", "Catalog", "Catálogo"),
 "painel": ("Meu painel", "My dashboard", "Mi panel"),
 "sair": ("Sair", "Sign out", "Salir"),
 "entrar": ("Entrar", "Sign in", "Entrar"),
 "criar_conta": ("Criar conta", "Create account", "Crear cuenta"),
 "criar_gratis": ("Criar conta grátis", "Create free account", "Crear cuenta gratis"),
 "publique_titulo": ("Publique seu livro", "Publish your book", "Publica tu libro"),
 "publique_h1": ("Publique seu livro na Estante", "Publish your book on Estante", "Publica tu libro en Estante"),
 "publique_texto": ("Crie sua conta, envie capa e PDF, escolha o preço e seu livro entra no catálogo.",
   "Create your account, upload cover and PDF, set the price and your book joins the catalog.",
   "Crea tu cuenta, sube portada y PDF, elige el precio y tu libro entra al catálogo."),
 "ganha_venda": ("Você ganha <b>R$ {v:.2f} por venda</b>, pago por Pix. Sem taxa, sem exclusividade.",
   "You earn <b>R$ {v:.2f} per sale</b>, paid via Pix. No fee, no exclusivity.",
   "Ganas <b>R$ {v:.2f} por venta</b>, pagados por Pix. Sin cuota, sin exclusividad."),
 "criar_autor": ("Criar conta de autor", "Create author account", "Crear cuenta de autor"),
 "nome": ("Nome", "Name", "Nombre"),
 "senha": ("Senha", "Password", "Contraseña"),
 "chave_pix_receber": ("Chave Pix (para receber)", "Pix key (to receive payments)", "Clave Pix (para recibir)"),
 "esqueci": ("Esqueci minha senha", "I forgot my password", "Olvidé mi contraseña"),
 "recuperar": ("Recuperar senha", "Recover password", "Recuperar contraseña"),
 "codigo_rec": ("Código de recuperação (recebido ao criar conta)", "Recovery code (given when you created the account)", "Código de recuperación (recibido al crear la cuenta)"),
 "nova_senha": ("Nova senha", "New password", "Nueva contraseña"),
 "trocar_senha": ("Trocar senha", "Change password", "Cambiar contraseña"),
 "sem_codigo": ("Sem código? Fale com a Estante pelo WhatsApp da loja.", "No code? Talk to Estante on the store WhatsApp.", "¿Sin código? Habla con Estante por el WhatsApp de la tienda."),
 "nenhum_livro": ("Nenhum livro ainda.", "No books yet.", "Ningún libro aún."),
 "amostra": ("Amostra grátis (5 páginas)", "Free preview (5 pages)", "Vista previa gratis (5 páginas)"),
 "comprar_pix": ("Comprar com Pix", "Buy with Pix", "Comprar con Pix"),
 "comprar": ("Comprar", "Buy", "Comprar"),
 "ola": ("Olá", "Hello", "Hola"),
 "ganhos": ("Ganhos acumulados", "Total earnings", "Ganancias acumuladas"),
 "em_saques": ("Em saques (pendentes/pagos)", "In withdrawals (pending/paid)", "En retiros (pendientes/pagados)"),
 "saldo_disp": ("Saldo disponível para saque", "Available balance", "Saldo disponible para retirar"),
 "pix_cadastrada": ("Chave Pix cadastrada", "Registered Pix key", "Clave Pix registrada"),
 "valor_saque": ("Valor do saque (R$)", "Withdrawal amount (R$)", "Valor del retiro (R$)"),
 "pedir_saque": ("Pedir saque Pix", "Request Pix withdrawal", "Pedir retiro Pix"),
 "cadastre_pix": ("Cadastre uma chave Pix para poder sacar.", "Register a Pix key to withdraw.", "Registra una clave Pix para poder retirar."),
 "saque_a_partir": ("Saque a partir de R$ {v:.2f} de saldo disponível.", "Withdrawals from R$ {v:.2f} of available balance.", "Retiros desde R$ {v:.2f} de saldo disponible."),
 "publicar_novo": ("Publicar novo livro", "Publish a new book", "Publicar un libro nuevo"),
 "hist_saques": ("Histórico de saques", "Withdrawal history", "Historial de retiros"),
 "nenhum_saque": ("Nenhum saque ainda.", "No withdrawals yet.", "Ningún retiro aún."),
 "meus_livros": ("Meus livros", "My books", "Mis libros"),
 "publicar_livro": ("Publicar livro", "Publish book", "Publicar libro"),
 "titulo": ("Título", "Title", "Título"),
 "genero": ("Gênero", "Genre", "Género"),
 "faixa": ("Faixa etária", "Age range", "Edad recomendada"),
 "faixa_ex": ("ex.: 3 a 6 anos", "e.g. ages 3 to 6", "ej.: 3 a 6 años"),
 "sinopse": ("Sinopse", "Synopsis", "Sinopsis"),
 "preco_min": ("Preço (mínimo R$ {v:.2f})", "Price (minimum R$ {v:.2f})", "Precio (mínimo R$ {v:.2f})"),
 "ganha_venda_curto": ("Você ganha <b>R$ {v:.2f} por venda</b>.", "You earn <b>R$ {v:.2f} per sale</b>.", "Ganas <b>R$ {v:.2f} por venta</b>."),
 "amostra_auto": ("A amostra grátis das <b>primeiras 5 páginas</b> é gerada automaticamente do PDF. O PDF completo fica privado.",
   "The free preview of the <b>first 5 pages</b> is generated automatically from the PDF. The full PDF stays private.",
   "La vista previa gratis de las <b>primeras 5 páginas</b> se genera automáticamente del PDF. El PDF completo queda privado."),
 "capa": ("Capa (JPG/PNG)", "Cover (JPG/PNG)", "Portada (JPG/PNG)"),
 "pdf_livro": ("PDF do livro", "Book PDF", "PDF del libro"),
 "direitos": ("Declaro que a obra é minha e tenho os direitos.", "I declare the work is mine and I hold the rights.", "Declaro que la obra es mía y tengo los derechos."),
 "enviar_pub": ("Enviar para publicação", "Submit for publication", "Enviar para publicación"),
 "finalizar": ("Finalizar compra", "Checkout", "Finalizar compra"),
 "total": ("Total", "Total", "Total"),
 "pix_baixa_varios": ("Pagamento por Pix. Depois de pagar, você baixa os ebooks aqui mesmo.",
   "Pay with Pix. After paying, you download the ebooks right here.",
   "Pago por Pix. Después de pagar, descargas los ebooks aquí mismo."),
 "pix_baixa_um": ("Pagamento por Pix. Depois de pagar, você baixa o ebook aqui mesmo.",
   "Pay with Pix. After paying, you download the ebook right here.",
   "Pago por Pix. Después de pagar, descargas el ebook aquí mismo."),
 "seu_nome": ("Seu nome", "Your name", "Tu nombre"),
 "seu_email": ("Seu e-mail", "Your email", "Tu correo"),
 "seu_cpf": ("Seu CPF (só números)", "Your CPF (numbers only)", "Tu CPF (solo números)"),
 "gerar_pix": ("Gerar Pix", "Generate Pix", "Generar Pix"),
 "prefere_ajuda": ("Prefere ajuda?", "Prefer help?", "¿Prefieres ayuda?"),
 "comprar_whats": ("Comprar pelo WhatsApp", "Buy via WhatsApp", "Comprar por WhatsApp"),
 "pag_confirmado": ("Pagamento confirmado!", "Payment confirmed!", "¡Pago confirmado!"),
 "baixar": ("Baixar", "Download", "Descargar"),
 "guarde_link": ("Guarde este link para baixar de novo.", "Keep this link to download again.", "Guarda este enlace para descargar de nuevo."),
 "aguardando": ("Aguardando pagamento", "Waiting for payment", "Esperando el pago"),
 "aguardando_texto": ("Pague o Pix e recarregue esta página. O ebook só libera depois da confirmação.",
   "Pay the Pix and reload this page. The ebook unlocks only after confirmation.",
   "Paga el Pix y recarga esta página. El ebook se libera solo tras la confirmación."),
 "ja_paguei": ("Já paguei, conferir", "I paid, check now", "Ya pagué, verificar"),
 "nao_encontrado": ("Não encontrado", "Not found", "No encontrado"),
 "livro_nao_encontrado": ("Livro não encontrado", "Book not found", "Libro no encontrado"),
 "pedido": ("Pedido", "Order", "Pedido"),
}
TITULOS = {"Publique seu livro": "publique_titulo", "Criar conta": "criar_conta",
 "Entrar": "entrar", "Recuperar senha": "recuperar", "Catálogo": "catalogo",
 "Meu painel": "painel", "Publicar livro": "publicar_livro", "Comprar": "comprar",
 "Pedido": "pedido", "Pagamento confirmado": "pag_confirmado",
 "Aguardando pagamento": "aguardando"}

def lang_atual():
    return getattr(_LOCAL, "lang", "pt")

def t(chave, **kw):
    txt = TRADUCOES[chave][{"pt": 0, "en": 1, "es": 2}[lang_atual()]]
    return txt.format(**kw) if kw else txt

def definir_lang(handler):
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
    lang = (qs.get("lang", [""])[0] or "").lower()
    if lang in ("pt", "en", "es"):
        _LOCAL.lang = lang
        handler._set_lang = lang
    else:
        ck = SimpleCookie(handler.headers.get("Cookie", ""))
        salvo = ck["estante_lang"].value.lower() if "estante_lang" in ck else "pt"
        _LOCAL.lang = salvo if salvo in ("pt", "en", "es") else "pt"
        handler._set_lang = None
    return _LOCAL.lang


def pagina(titulo, corpo, autor=None):
    lang = lang_atual()
    q = "" if lang == "pt" else f"?lang={lang}"
    nav = (f'<a href="https://converterfoto.com.br/">{t("voltar_loja")}</a> '
           f'<a href="/{q}">Estante Autor</a> <a href="/catalogo{q}">{t("catalogo")}</a>')
    if autor:
        nav += f' <a href="/painel{q}">{t("painel")}</a>'
        if is_admin(autor): nav += ' <a href="/admin-painel">Admin</a>'
        nav += f' <a href="/sair">{t("sair")}</a>'
    else:
        nav += f' <a href="/entrar{q}">{t("entrar")}</a> <a href="/cadastrar{q}">{t("criar_conta")}</a>'
    sel = " ".join(
        f'<a href="?lang={l}"{" style=color:#fff" if l == lang else ""}>{l.upper()}</a>'
        for l in ("pt", "en", "es"))
    nav += f' <span style="margin-left:auto">{sel}</span>'
    titulo_t = t(TITULOS[titulo]) if titulo in TITULOS else titulo
    return f"<!DOCTYPE html><html lang={'pt-BR' if lang == 'pt' else lang}><head><meta charset=utf-8>" \
           f"<meta name=viewport content='width=device-width,initial-scale=1'>" \
           f"<title>{html.escape(titulo_t)} — Estante</title><style>{CSS}</style></head>" \
           f"<body><header style='display:flex;gap:16px;align-items:center;flex-wrap:wrap'>{nav}</header><main>{corpo}</main></body></html>".encode()

def parse_multipart(body, ctype):
    boundary = ctype.split("boundary=")[-1].strip().encode()
    campos, arquivos = {}, {}
    for parte in body.split(b"--" + boundary):
        if b"\r\n\r\n" not in parte: continue
        cab, dados = parte.split(b"\r\n\r\n", 1)
        if dados.endswith(b"\r\n"): dados = dados[:-2]  # nao usar rstrip: corrompe binario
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

IMPORT_TOKEN = os.environ.get("IMPORT_TOKEN", "")

def admin_ok(headers):
    return bool(IMPORT_TOKEN) and secrets.compare_digest(headers.get("X-Import-Token",""), IMPORT_TOKEN)

PAGINAS_PUBLICAS = {"/", "/catalogo", "/carrinho", "/cadastrar", "/entrar", "/recuperar"}
def pagina_publica(p):
    return p in PAGINAS_PUBLICAS or p.startswith("/comprar/") or p.startswith("/loja/")

BOTS = ("bot", "crawler", "spider", "healthcheck", "headless", "curl",
        "wget", "python-requests", "go-http-client", "uptime", "pingdom",
        "facebookexternalhit", "slurp", "bingpreview", "lighthouse")

def registrar_visita(headers, client_ip, p, forcar=False):
    """Conta visita sem guardar dado pessoal: so pagina + hash(IP+UA com salt).

    forcar=True: beacon da loja principal (pagina ja validada como loja:<p>).
    """
    if not forcar and not pagina_publica(p): return
    ua = headers.get("User-Agent", "")
    if not ua or any(b in ua.lower() for b in BOTS): return
    ip = (headers.get("X-Forwarded-For", "").split(",")[0].strip() or client_ip or "")
    salt = IMPORT_TOKEN or "estante-visitas-v1"
    vh = hashlib.sha256(f"{salt}|{ip}|{ua}".encode()).hexdigest()
    try:
        c = db()
        c.execute("INSERT INTO visitas(pagina,visitante_hash) VALUES(?,?)", (p[:120], vh))
        c.commit(); c.close()
    except Exception:
        pass  # visita nunca quebra a pagina

def stats_visitas(c):
    """Hoje/7 dias no fuso de Natal (UTC-3); criado e gravado em UTC."""
    import datetime
    agora_utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    hoje_local = (agora_utc - datetime.timedelta(hours=3)).date()
    inicio_hoje = datetime.datetime.combine(hoje_local, datetime.time()) + datetime.timedelta(hours=3)
    inicio_7d = inicio_hoje - datetime.timedelta(days=6)
    fmt = "%Y-%m-%d %H:%M:%S"
    def conta(sql, args=()):
        return c.execute(sql, args).fetchone()["n"]
    return {
        "hoje": conta("SELECT COUNT(*) n FROM visitas WHERE criado>=?", (inicio_hoje.strftime(fmt),)),
        "unicos_hoje": conta("SELECT COUNT(DISTINCT visitante_hash) n FROM visitas WHERE criado>=?",
                             (inicio_hoje.strftime(fmt),)),
        "sete_dias": conta("SELECT COUNT(*) n FROM visitas WHERE criado>=?", (inicio_7d.strftime(fmt),)),
        "total": conta("SELECT COUNT(*) n FROM visitas"),
        "top": c.execute("SELECT pagina,COUNT(*) n FROM visitas WHERE criado>=? "
                         "GROUP BY pagina ORDER BY n DESC, pagina LIMIT 10",
                         (inicio_7d.strftime(fmt),)).fetchall(),
    }

def mascara_pix(pix):
    pix=(pix or "").strip()
    if not pix: return "(sem chave Pix cadastrada)"
    if "@" in pix:
        nome,dom=pix.split("@",1)
        return (nome[:2]+"***@"+dom) if len(nome)>2 else ("***@"+dom)
    if len(pix)<=6: return "***"+pix[-2:]
    return pix[:3]+"***"+pix[-2:]

def saldo_autor(c, autor_id):
    """(ganhos de vendas pagas, reservado em saques pendente/pago, disponivel)"""
    ganho=float(c.execute("SELECT COALESCE(SUM(v.ganho),0) g FROM vendas v JOIN livros l "
                          "ON l.id=v.livro_id WHERE l.autor_id=? AND v.status='pago'",(autor_id,)).fetchone()["g"] or 0)
    reservado=float(c.execute("SELECT COALESCE(SUM(valor),0) g FROM saques "
                              "WHERE autor_id=? AND status IN ('pendente','pago')",(autor_id,)).fetchone()["g"] or 0)
    return round(ganho,2), round(reservado,2), round(ganho-reservado,2)
WHATSAPP_LOJA = os.environ.get("WHATSAPP_LOJA", "5584994552915")

def livro_por_store(c, store_id):
    return c.execute("SELECT * FROM livros WHERE store_id=? AND status='publicado'", (store_id,)).fetchone()

def expandir_entrega(c, livro_ids):
    """Livros comprados -> livros p/ baixar (combo expande p/ membros, sem duplicar PDF)."""
    out, vistos = [], set()
    for lid in livro_ids:
        l = c.execute("SELECT * FROM livros WHERE id=?", (lid,)).fetchone()
        if not l: continue
        membros = []
        if getv(l, "entrega_store_ids"):
            try: membros = json.loads(l["entrega_store_ids"])
            except Exception: membros = []
        if membros:
            for sid in membros:
                m = livro_por_store(c, sid)
                if m and m["id"] not in vistos:
                    vistos.add(m["id"]); out.append(m)
        elif l["id"] not in vistos:
            vistos.add(l["id"]); out.append(l)
    return out

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def autor(self):
        ck = SimpleCookie(self.headers.get("Cookie", ""))
        if "sessao" not in ck: return None
        c = db(); r = c.execute("SELECT a.* FROM sessoes s JOIN autores a ON a.id=s.autor_id "
                                 "WHERE s.token=?", (ck["sessao"].value,)).fetchone(); c.close()
        return r
    def csrf(self):
        ck = SimpleCookie(self.headers.get("Cookie", ""))
        token = ck["sessao"].value if "sessao" in ck else ""
        return hashlib.sha256(("csrf:" + token).encode()).hexdigest()[:32]
    def send_html(self, b, code=200, extra=None):
        extra = list(extra or [])
        if getattr(self, "_set_lang", None):
            extra.append(("Set-Cookie", f"estante_lang={self._set_lang}; Path=/; Max-Age=31536000"))
            self._set_lang = None
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        for k, v in extra: self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def redir(self, url, extra=None):
        self.send_html(b"", 302, [("Location", url)] + (extra or []))
    def form(self):
        n = int(self.headers.get("Content-Length", 0)); body = self.rfile.read(n); self._raw = body
        ct = self.headers.get("Content-Type", "")
        if "multipart" in ct: return parse_multipart(body, ct)
        return dict(urllib.parse.parse_qsl(body.decode())), {}

    def do_GET(self):
        definir_lang(self)
        p = urllib.parse.urlparse(self.path).path
        if p == "/healthz":  # health check do Render
            self.send_response(200); self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "2")
            self.end_headers(); return self.wfile.write(b"ok")
        if p == "/visita":  # beacon da loja principal (converterfoto.com.br)
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            pagina_loja = re.sub(r"[^a-z0-9/_-]", "", (qs.get("p", ["home"])[0] or "home").lower())[:40] or "home"
            registrar_visita(self.headers,
                             self.client_address[0] if self.client_address else "",
                             "loja:" + pagina_loja, forcar=True)
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers(); return
        if p == "/api/livros":  # vitrine "Novos autores" da loja principal
            c = db(); livros = c.execute(
                "SELECT l.id,l.titulo,l.preco,l.sinopse,l.genero,l.faixa,l.amostra_url,"
                "CASE WHEN l.previa_bytes IS NOT NULL OR l.pdf_bytes IS NOT NULL OR l.previa IS NOT NULL THEN 1 ELSE 0 END tem_previa,"
                "a.nome autor FROM livros l JOIN autores a "
                "ON a.id=l.autor_id WHERE l.status='publicado' AND l.store_id IS NULL "
                "ORDER BY l.id DESC LIMIT 60").fetchall(); c.close()
            base = "https://estante-autor.onrender.com"
            dados = [{"id": l["id"], "titulo": l["titulo"], "autor": l["autor"],
                      "preco": l["preco"], "sinopse": l["sinopse"] or "",
                      "genero": getv(l, "genero") or "", "faixa": getv(l, "faixa") or "",
                      "capa_url": f"{base}/capa/{l['id']}",
                      "comprar_url": f"{base}/comprar/{l['id']}",
                      "previa_url": (getv(l, "amostra_url") or (f"{base}/previa/{l['id']}" if getv(l, "tem_previa") else ""))} for l in livros]
            corpo = json.dumps(dados, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json;charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers(); return self.wfile.write(corpo)
        registrar_visita(self.headers, self.client_address[0] if self.client_address else "", p)
        a = self.autor()
        if p == "/":
            return self.send_html(pagina("Publique seu livro",
                f"<h1>{t('publique_h1')}</h1><div class=card>"
                f"<p>{t('publique_texto')}</p>"
                f"<p>{t('ganha_venda', v=GANHO)}</p>"
                f"<p><a href=/cadastrar><button>{t('criar_gratis')}</button></a></p></div>", a))
        if p == "/cadastrar":
            return self.send_html(pagina("Criar conta",
                f"<h1>{t('criar_autor')}</h1><form method=post class=card>"
                f"{t('nome')}<input name=nome required>E-mail<input name=email type=email required>"
                f"{t('senha')}<input name=senha type=password required minlength=6>"
                f"{t('chave_pix_receber')}<input name=pix required>"
                f"<button>{t('criar_conta')}</button></form>", a))
        if p == "/entrar":
            return self.send_html(pagina("Entrar",
                f"<h1>{t('entrar')}</h1><form method=post class=card>"
                "E-mail<input name=email type=email required>"
                f"{t('senha')}<input name=senha type=password required>"
                f"<button>{t('entrar')}</button><p><a href=/recuperar>{t('esqueci')}</a></p></form>", a))
        if p == "/recuperar":
            return self.send_html(pagina("Recuperar senha",
                f"<h1>{t('recuperar')}</h1><form method=post class=card>"
                "E-mail<input name=email type=email required>"
                f"{t('codigo_rec')}<input name=codigo required>"
                f"{t('nova_senha')}<input name=senha type=password required minlength=6>"
                f"<button>{t('trocar_senha')}</button>"
                f"<p>{t('sem_codigo')}</p></form>", a))
        if p == "/sair":
            return self.redir("/", [("Set-Cookie", "sessao=; Max-Age=0; Path=/")])
        if p == "/catalogo":
            c = db(); livros = c.execute("SELECT l.*,a.nome autor FROM livros l JOIN autores a "
                "ON a.id=l.autor_id WHERE l.status='publicado' AND l.store_id IS NULL ORDER BY l.id DESC").fetchall(); c.close()
            cards = "".join(f"<div class=card><img src='/capa/{l['id']}'>"
                f"<h3>{html.escape(l['titulo'])}</h3><p>{html.escape(l['autor'])}</p>"
                f"<p>{html.escape(l['sinopse'] or '')}</p><b>R$ {l['preco']:.2f}</b>"
                + f"<p><a href='{html.escape(getv(l,'amostra_url') or ('/previa/'+str(l['id'])))}' target=_blank><button type=button>👀 {t('amostra')}</button></a></p>"
                + f"<p><a href='/comprar/{l['id']}'><button>{t('comprar_pix')}</button></a></p></div>" for l in livros)
            return self.send_html(pagina("Catálogo",
                f"<h1>{t('catalogo')}</h1><div class=grid>{cards or f'<p>{t("nenhum_livro")}</p>'}</div>", a))
        if p == "/painel":
            if not a: return self.redir("/entrar")
            c = db()
            livros = c.execute("SELECT * FROM livros WHERE autor_id=? ORDER BY id DESC", (a["id"],)).fetchall()
            ganho, reservado, disponivel = saldo_autor(c, a["id"])
            saques = c.execute("SELECT * FROM saques WHERE autor_id=? ORDER BY id DESC", (a["id"],)).fetchall()
            c.close()
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            aviso = ""
            if qs.get("saque",[""])[0]=="ok":
                aviso="<p class=ok>Pedido de saque registrado! Você recebe no Pix cadastrado.</p>"
            elif qs.get("saque",[""])[0]=="erro":
                aviso=f"<p class=erro>Não deu para pedir o saque. Valor mínimo R$ {SAQUE_MIN:.2f} e no máximo o saldo disponível.</p>"
            botao_saque = f"{t('pedir_saque')}: R$ {disponivel:.2f}".replace(".", ",")
            if disponivel >= SAQUE_MIN and (a["pix"] or "").strip():
                form_saque=(f"<form method=post action=/saque>{t('valor_saque')}<input name=valor type=number "
                            f"step=0.01 min={SAQUE_MIN:.2f} max={disponivel:.2f} value={disponivel:.2f} required>"
                            f"<button>{botao_saque}</button></form>")
            elif not (a["pix"] or "").strip():
                form_saque=(f"<p><button type=button disabled>{botao_saque}</button></p>"
                            f"<p>{t('cadastre_pix')}</p>")
            else:
                form_saque=(f"<p><button type=button disabled>{botao_saque}</button></p>"
                            f"<p>{t('saque_a_partir', v=SAQUE_MIN)}</p>")
            hist = "".join(f"<div class=card>Saque <b>R$ {float(sq['valor']):.2f}</b> — {html.escape(sq['status'])}"
                           f" — pedido em {html.escape(str(sq['criado'] or ''))}"
                           + (f" — pago em {html.escape(str(sq['pago_em']))}" if getv(sq,'pago_em') else "")
                           + f"<br>Pix: {html.escape(mascara_pix(sq['pix']))}</div>" for sq in saques)
            linhas = "".join(f"<div class=card><b>{html.escape(l['titulo'])}</b> — R$ {l['preco']:.2f} "
                f"(você ganha R$ {float(getv(l,'ganho_venda') or GANHO):.2f}/venda) — status: {l['status']}</div>" for l in livros)
            return self.send_html(pagina("Meu painel",
                f"<h1>{t('ola')}, {html.escape(a['nome'])}</h1>{aviso}"
                f"<div class=card>{t('ganhos')}: <b>R$ {ganho:.2f}</b><br>"
                f"{t('em_saques')}: <b>R$ {reservado:.2f}</b><br>"
                f"{t('saldo_disp')}: <b>R$ {disponivel:.2f}</b>"
                f"{form_saque}"
                f"{t('pix_cadastrada')}: <b>{html.escape(mascara_pix(a['pix']))}</b></div>"
                f"<p><a href=/publicar><button>{t('publicar_novo')}</button></a></p>"
                f"<h2>{t('hist_saques')}</h2>{hist or f'<p>{t("nenhum_saque")}</p>'}"
                f"<h2>{t('meus_livros')}</h2>{linhas or f'<p>{t("nenhum_livro")}</p>'}", a))
        if p == "/publicar":
            if not a: return self.redir("/entrar")
            return self.send_html(pagina("Publicar livro",
                f"<h1>{t('publicar_livro')}</h1><form method=post enctype=multipart/form-data class=card>"
                f"{t('titulo')}<input name=titulo required>{t('genero')}<select name=genero required>"
                + "".join(f"<option>{html.escape(g)}</option>" for g in GENEROS) + "</select>"
                f"{t('faixa')}<input name=faixa placeholder='{t('faixa_ex')}'>"
                f"{t('sinopse')}<textarea name=sinopse rows=4></textarea>"
                f"{t('preco_min', v=PRECO_MIN)}<input name=preco type=number step=0.01 min={PRECO_MIN} value=9.90 required>"
                f"<p>{t('ganha_venda_curto', v=GANHO)}</p>"
                f"<p>{t('amostra_auto')}</p>"
                f"{t('capa')}<input name=capa type=file accept='image/*' required>"
                f"{t('pdf_livro')}<input name=pdf type=file accept='application/pdf' required>"
                "<label><input type=checkbox name=direitos required style='width:auto'> "
                f"{t('direitos')}</label><br><br>"
                f"<button>{t('enviar_pub')}</button></form>", a))
        if p.startswith("/previa/"):
            c=db(); l=c.execute("SELECT previa,previa_bytes,pdf_bytes FROM livros WHERE id=? AND status='publicado'",(p.split("/")[-1],)).fetchone(); c.close()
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
            if l and getv(l,"pdf_bytes"):
                nome,data=gera_previa(blob(l["pdf_bytes"]), secrets.token_hex(8)+"-amostra.pdf")
                if data:
                    self.send_response(200); self.send_header("Content-Type","application/pdf")
                    self.send_header("Content-Length",str(len(data)))
                    self.send_header("Content-Disposition","inline; filename=amostra-5-paginas.pdf")
                    self.end_headers(); return self.wfile.write(data)
            return self.send_html(pagina("404","<h1>Amostra não encontrada</h1>",a),404)
        if p == "/admin-painel":
            if not is_admin(a):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>",a),404)
            c = db()
            autores = c.execute("SELECT * FROM autores ORDER BY id").fetchall()
            livros = c.execute("SELECT l.id,l.titulo,l.preco,l.status,l.store_id,l.criado,a.nome autor "
                               "FROM livros l JOIN autores a ON a.id=l.autor_id ORDER BY l.id DESC LIMIT 50").fetchall()
            n_livros = c.execute("SELECT COUNT(*) n FROM livros").fetchone()["n"]
            vendas = {}
            for st in ("pago", "pendente"):
                vendas[st] = c.execute(
                    "SELECT v.id,v.valor,v.ganho,v.email,v.status,v.pagamento_id,v.criado,l.titulo "
                    "FROM vendas v LEFT JOIN livros l ON l.id=v.livro_id WHERE v.status=? "
                    "ORDER BY v.id DESC LIMIT 50", (st,)).fetchall()
            totais = {r["status"]: r for r in c.execute(
                "SELECT status,COUNT(*) n,COALESCE(SUM(valor),0) total FROM vendas "
                "WHERE status IN ('pago','pendente') GROUP BY status").fetchall()}
            saques_pend = c.execute(
                "SELECT s.*,a.nome autor,a.email FROM saques s JOIN autores a ON a.id=s.autor_id "
                "WHERE s.status='pendente' ORDER BY s.id").fetchall()
            saldos = {au["id"]: saldo_autor(c, au["id"]) for au in autores}
            n_livros_autor = {r["autor_id"]: r["n"] for r in c.execute(
                "SELECT autor_id,COUNT(*) n FROM livros GROUP BY autor_id").fetchall()}
            visitas = stats_visitas(c)
            c.close()
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            aviso = ""
            if qs.get("saque", [""])[0] == "ok":
                aviso = "<p class=ok>Saque atualizado.</p>"
            elif qs.get("saque", [""])[0] == "erro":
                aviso = "<p class=erro>Não deu para atualizar esse saque (talvez já finalizado).</p>"
            def tot(st, campo):
                r = totais.get(st)
                return (r[campo] if r else 0)
            resumo = (f"<div class=card>Autores: <b>{len(autores)}</b> · Livros: <b>{n_livros}</b><br>"
                      f"Vendas pagas: <b>{tot('pago','n')}</b> ({brl(tot('pago','total'))}) · "
                      f"Vendas pendentes: <b>{tot('pendente','n')}</b> ({brl(tot('pendente','total'))})<br>"
                      f"Saques pendentes: <b>{len(saques_pend)}</b> "
                      f"({brl(sum(float(s['valor']) for s in saques_pend))})</div>")
            linhas_autores = "".join(
                f"<div class=card><b>{html.escape(au['nome'] or '')}</b> — {html.escape(au['email'] or '')}<br>"
                f"Livros: {n_livros_autor.get(au['id'], 0)} · Ganhos: {brl(saldos[au['id']][0])} · "
                f"Em saques: {brl(saldos[au['id']][1])} · "
                f"<b>Saldo disponível: {brl(saldos[au['id']][2])}</b><br>"
                f"Pix: {html.escape(mascara_pix(au['pix']))}</div>" for au in autores)
            def linhas_vendas(st):
                return "".join(
                    f"<div class=card>#{v['id']} <b>{html.escape(v['titulo'] or '(livro removido)')}</b> — "
                    f"{brl(v['valor'])} (ganho autor {brl(v['ganho'])})<br>"
                    f"Comprador: {html.escape(v['email'] or '')} · {html.escape(str(v['criado'] or ''))}"
                    + (f" · pagamento {html.escape(str(v['pagamento_id']))}" if v["pagamento_id"] else "")
                    + "</div>" for v in vendas[st])
            linhas_livros = "".join(
                f"<div class=card><b>{html.escape(l['titulo'] or '')}</b> — {html.escape(l['autor'] or '')} · "
                f"{brl(l['preco'])} · status: {html.escape(l['status'] or '')}"
                + (f" · loja id {l['store_id']}" if getv(l, "store_id") else "") + "</div>" for l in livros)
            csrf = self.csrf()
            linhas_saques = "".join(
                f"<div class=card><b>{brl(s['valor'])}</b> para {html.escape(s['autor'] or '')} "
                f"({html.escape(s['email'] or '')})<br>Pix: <b>{html.escape(s['pix'] or '')}</b> · "
                f"pedido em {html.escape(str(s['criado'] or ''))}"
                f"<form method=post action=/admin-painel/saque/{s['id']}/pago style='display:inline' "
                f"onsubmit=\"return confirm('Marcar saque como pago? Pague o Pix antes.')\">"
                f"<input type=hidden name=csrf value={csrf}><button>Marcar pago</button></form> "
                f"<form method=post action=/admin-painel/saque/{s['id']}/recusado style='display:inline' "
                f"onsubmit=\"return confirm('Recusar este saque? O saldo volta para o autor.')\">"
                f"<input type=hidden name=csrf value={csrf}><button>Recusar</button></form></div>"
                for s in saques_pend)
            top_visitas = "".join(
                f"<div class=card>{html.escape(v['pagina'] or '')} — <b>{v['n']}</b> visita(s)</div>"
                for v in visitas["top"])
            bloco_visitas = (
                f"<h2>Visitantes</h2><div class=card>"
                f"Hoje: <b>{visitas['hoje']}</b> visita(s) · "
                f"Visitantes únicos hoje: <b>{visitas['unicos_hoje']}</b><br>"
                f"Últimos 7 dias: <b>{visitas['sete_dias']}</b> · Total: <b>{visitas['total']}</b></div>"
                f"<h3>Páginas mais vistas (7 dias)</h3>{top_visitas or '<p>Nenhuma visita ainda.</p>'}")
            return self.send_html(pagina("Admin",
                f"<h1>Painel admin</h1>{aviso}{resumo}{bloco_visitas}"
                f"<h2>Saques pendentes</h2>{linhas_saques or '<p>Nenhum saque pendente.</p>'}"
                f"<h2>Autores e saldos</h2>{linhas_autores or '<p>Nenhum autor.</p>'}"
                f"<h2>Vendas pagas</h2>{linhas_vendas('pago') or '<p>Nenhuma venda paga.</p>'}"
                f"<h2>Vendas pendentes</h2>{linhas_vendas('pendente') or '<p>Nenhuma venda pendente.</p>'}"
                f"<h2>Livros (últimos 50 de {n_livros})</h2>{linhas_livros or '<p>Nenhum livro.</p>'}", a))
        if p == "/admin/saques":
            if not admin_ok(self.headers):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>",a),404)
            c=db(); rows=c.execute("SELECT s.*,a.nome autor,a.email FROM saques s "
                                   "JOIN autores a ON a.id=s.autor_id ORDER BY s.id DESC").fetchall(); c.close()
            dados=[{"id":r["id"],"autor_id":r["autor_id"],"autor":r["autor"],"email":r["email"],
                    "valor":float(r["valor"]),"pix":r["pix"],"status":r["status"],
                    "criado":str(r["criado"] or ""),"pago_em":(str(r["pago_em"]) if getv(r,"pago_em") else None)}
                   for r in rows]
            return self.send_html(json.dumps(dados,ensure_ascii=False).encode())
        if p == "/admin/mapa-loja":
            if not IMPORT_TOKEN or not secrets.compare_digest(self.headers.get("X-Import-Token",""), IMPORT_TOKEN):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>",a),404)
            c=db(); rows=c.execute("SELECT store_id,id,preco,titulo FROM livros WHERE store_id IS NOT NULL ORDER BY store_id").fetchall(); c.close()
            dados={str(r["store_id"]):{"sistema_id":r["id"],"preco":r["preco"],"titulo":r["titulo"]} for r in rows}
            return self.send_html(json.dumps(dados,ensure_ascii=False).encode())
        if p == "/carrinho":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            sids = [int(x) for x in (qs.get("ids", [""])[0]).split(",") if x.strip().isdigit()]
            c=db(); livros=[livro_por_store(c, sid) for sid in sids]; c.close()
            livros=[l for l in livros if l]
            if not livros: return self.send_html(pagina("404","<h1>Nenhum livro no carrinho</h1>",a),404)
            total=sum(float(l["preco"]) for l in livros)
            linhas="".join(f"<p>{html.escape(l['titulo'])} — <b>R$ {l['preco']:.2f}</b></p>" for l in livros)
            return self.send_html(pagina("Comprar",
                f"<h1>{t('finalizar')}</h1><div class=card>{linhas}<p>{t('total')}: <b>R$ {total:.2f}</b></p>"
                f"<p>{t('pix_baixa_varios')}</p>"
                f"<form method=post action='/carrinho?ids={','.join(str(x) for x in sids)}'>{t('seu_nome')}<input name=nome required>{t('seu_email')}<input name=email type=email required>"
                f"{t('seu_cpf')}<input name=cpf inputmode=numeric required>"
                f"<button>{t('gerar_pix')}</button></form>"
                f"<p>{t('prefere_ajuda')} <a href='https://wa.me/{WHATSAPP_LOJA}' target=_blank>{t('comprar_whats')}</a></p></div>", a))
        if p.startswith("/comprar/") or p.startswith("/loja/"):
            c=db()
            if p.startswith("/loja/"):
                sid=p.split("/")[-1]
                l=livro_por_store(c, int(sid)) if sid.isdigit() else None
            else:
                l=c.execute("SELECT * FROM livros WHERE id=? AND status='publicado'",(p.split("/")[-1],)).fetchone()
            c.close()
            if not l: return self.send_html(pagina("404","<h1>Livro não encontrado</h1>",a),404)
            amostra = f"<p><a href='{html.escape(getv(l,'amostra_url') or ('/previa/'+str(l['id'])))}' target=_blank><button type=button>👀 {t('amostra')}</button></a></p>"
            return self.send_html(pagina("Comprar",
                f"<h1>{html.escape(l['titulo'])}</h1><div class=card>"
                f"<p><img src='/capa/{l['id']}' alt='' style='width:180px;max-width:100%;border-radius:10px'></p>"
                f"<b>R$ {l['preco']:.2f}</b>{amostra}"
                f"<p>{t('pix_baixa_um')}</p>"
                f"<form method=post>{t('seu_nome')}<input name=nome required>{t('seu_email')}<input name=email type=email required>"
                f"{t('seu_cpf')}<input name=cpf inputmode=numeric required>"
                f"<button>{t('gerar_pix')}</button></form>"
                f"<p>{t('prefere_ajuda')} <a href='https://wa.me/{WHATSAPP_LOJA}' target=_blank>{t('comprar_whats')}</a></p></div>", a))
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
                ids=[]
                if getv(v,"itens"):
                    try: ids=json.loads(v["itens"])
                    except Exception: ids=[]
                if not ids and v["livro_id"]: ids=[v["livro_id"]]
                c=db(); entregas=expandir_entrega(c, ids); c.close()
                botoes="".join(f"<p><a href='/baixar/{token}/{l['id']}'><button>{t('baixar')}: {html.escape(l['titulo'])}</button></a></p>" for l in entregas)
                return self.send_html(pagina("Pagamento confirmado",
                    f"<h1>{t('pag_confirmado')}</h1>{botoes or '<p>Seu ebook está sendo preparado. Fale com a loja pelo WhatsApp.</p>'}"
                    f"<p>{t('guarde_link')}</p>",a))
            return self.send_html(pagina("Aguardando pagamento",
                f"<h1>{t('aguardando')}</h1><p>{t('aguardando_texto')}</p>"
                f"<p><a href='/pedido/{token}'><button>{t('ja_paguei')}</button></a></p>",a))
        if p.startswith("/baixar/"):
            partes=p.split("/")[2:]
            token=partes[0] if partes else ""
            c=db(); v=c.execute("SELECT * FROM vendas WHERE token=? AND status='pago'",(token,)).fetchone()
            l=None
            if v:
                ids=[]
                if getv(v,"itens"):
                    try: ids=json.loads(v["itens"])
                    except Exception: ids=[]
                if not ids and v["livro_id"]: ids=[v["livro_id"]]
                entregas=expandir_entrega(c, ids)
                if len(partes)>1 and partes[1].isdigit():
                    l=next((x for x in entregas if x["id"]==int(partes[1])), None)
                elif len(entregas)==1:
                    l=entregas[0]
            c.close()
            if l and getv(l,"pdf_bytes"):
                data=blob(l["pdf_bytes"])
                tipo=(getv(l,"arquivo_tipo") or "pdf").lower()
                ctype="application/zip" if tipo=="zip" else "application/pdf"
                nome=re.sub(r"[^A-Za-z0-9_-]+","-",l["titulo"]).strip("-").lower()[:80] or "ebook"
                self.send_response(200); self.send_header("Content-Type",ctype)
                self.send_header("Content-Length",str(len(data)))
                self.send_header("Content-Disposition",f"attachment; filename={nome}.{tipo}")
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
        definir_lang(self)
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
        if p == "/saque":
            a = self.autor()
            if not a: return self.redir("/entrar")
            try: valor = round(float(str(campos.get("valor","")).replace(",",".")),2)
            except Exception: valor = 0
            pix = (a["pix"] or "").strip()
            if valor < SAQUE_MIN or not pix:
                return self.redir("/painel?saque=erro")
            c = db()
            try:
                # trava a linha do autor (PG) / o banco (SQLite) p/ pedidos simultaneos
                # nao passarem do saldo: o 2o so calcula depois que o 1o grava.
                if PG: c.execute("SELECT id FROM autores WHERE id=? FOR UPDATE",(a["id"],)).fetchone()
                else: c.execute("BEGIN IMMEDIATE")
                ganho, reservado, disponivel = saldo_autor(c, a["id"])
                if valor > disponivel + 0.001:
                    c.rollback(); c.close()
                    return self.redir("/painel?saque=erro")
                c.execute("INSERT INTO saques(autor_id,valor,pix,status) VALUES(?,?,?,'pendente')",
                          (a["id"], valor, pix))
                c.commit()
            except Exception as e:
                print("ERRO SAQUE:", e, flush=True)
                c.rollback(); c.close()
                return self.redir("/painel?saque=erro")
            c.close()
            return self.redir("/painel?saque=ok")
        if p.startswith("/admin-painel/saque/"):
            a = self.autor()
            if not is_admin(a):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>",a),404)
            if not secrets.compare_digest(campos.get("csrf", ""), self.csrf()):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>",a),404)
            partes = [x for x in p.split("/") if x]
            sid = partes[2] if len(partes) >= 3 else ""
            acao = partes[3].lower() if len(partes) >= 4 else ""
            if not sid.isdigit() or acao not in ("pago", "recusado"):
                return self.redir("/admin-painel?saque=erro")
            c = db()
            if acao == "pago":
                cur = c.execute("UPDATE saques SET status='pago', pago_em=CURRENT_TIMESTAMP "
                                "WHERE id=? AND status='pendente'", (int(sid),))
            else:
                cur = c.execute("UPDATE saques SET status='recusado' "
                                "WHERE id=? AND status='pendente'", (int(sid),))
            c.commit(); mudou = cur.rowcount; c.close()
            return self.redir("/admin-painel?saque=ok" if mudou else "/admin-painel?saque=erro")
        if p == "/admin/saques" or p.startswith("/admin/saques/"):
            if not admin_ok(self.headers):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>"),404)
            sid = campos.get("id","")
            acao = (campos.get("acao") or campos.get("status") or "").strip().lower()
            partes = [x for x in p.split("/") if x]
            if len(partes) >= 3 and partes[2].isdigit(): sid = partes[2]
            if len(partes) >= 4: acao = partes[3].lower()
            if acao in ("pagar","marcar_pago"): acao = "pago"
            if acao in ("recusar",): acao = "recusado"
            if not str(sid).isdigit() or acao not in ("pago","recusado"):
                return self.send_html(b'{"erro":"id/acao"}',400)
            c=db(); sq=c.execute("SELECT * FROM saques WHERE id=?",(int(sid),)).fetchone()
            if not sq:
                c.close(); return self.send_html(b'{"erro":"saque nao encontrado"}',404)
            if sq["status"] == acao:
                c.close(); return self.send_html(json.dumps({"ok":True,"id":int(sid),"status":acao,"ja_estava":True}).encode())
            if sq["status"] != "pendente":
                c.close(); return self.send_html(b'{"erro":"saque ja finalizado"}',409)
            if acao == "pago":
                c.execute("UPDATE saques SET status='pago', pago_em=CURRENT_TIMESTAMP WHERE id=? AND status='pendente'",(int(sid),))
            else:
                c.execute("UPDATE saques SET status='recusado' WHERE id=? AND status='pendente'",(int(sid),))
            c.commit(); c.close()
            return self.send_html(json.dumps({"ok":True,"id":int(sid),"status":acao}).encode())
        if p.startswith("/comprar/") or p.startswith("/loja/") or p == "/carrinho":
            c=db()
            if p == "/carrinho":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                sids = [int(x) for x in (qs.get("ids", [""])[0]).split(",") if x.strip().isdigit()]
                livros=[livro_por_store(c, sid) for sid in sids]
            elif p.startswith("/loja/"):
                sid=p.split("/")[-1]
                livros=[livro_por_store(c, int(sid))] if sid.isdigit() else []
            else:
                livros=[c.execute("SELECT * FROM livros WHERE id=? AND status='publicado'",(p.split("/")[-1],)).fetchone()]
            c.close()
            livros=[l for l in livros if l]
            if not livros: return self.send_html(pagina("404","<h1>Livro não encontrado</h1>"),404)
            if not MP_TOKEN:
                return self.send_html(pagina("Comprar","<p class=erro>Pix automático ainda não ativado. Compre pelo WhatsApp da loja.</p>"))
            total=round(sum(float(l["preco"]) for l in livros),2)
            ganho=round(sum(float(getv(l,"ganho_venda") or GANHO) for l in livros),2)
            descricao=livros[0]["titulo"] if len(livros)==1 else f"Estante: {len(livros)} ebooks"
            token=secrets.token_urlsafe(24)
            try:
                pag=mp_api("POST","/v1/payments",{
                    "transaction_amount": total,
                    "description": descricao[:200], "payment_method_id": "pix",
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
            c=db(); c.execute("INSERT INTO vendas(livro_id,valor,ganho,email,status,pagamento_id,token,itens) VALUES(?,?,?,?,?,?,?,?)",
                (livros[0]["id"], total, ganho, campos.get("email",""), "pendente", pid, token,
                 json.dumps([l["id"] for l in livros]))); c.commit(); c.close()
            tx=((pag.get("point_of_interaction") or {}).get("transaction_data") or {})
            qr=tx.get("qr_code",""); img=tx.get("qr_code_base64","")
            corpo=f"<h1>Pague com Pix</h1><div class=card><b>R$ {total:.2f}</b>"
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
        if p == "/admin/importar-loja":
            # Importação da loja principal (Willy Wonka). Só com IMPORT_TOKEN no Render.
            if not IMPORT_TOKEN or not secrets.compare_digest(self.headers.get("X-Import-Token",""), IMPORT_TOKEN):
                return self.send_html(pagina("404","<h1>Não encontrado</h1>"),404)
            try:
                store_id=int(campos["store_id"]); preco=float(campos["preco"])
            except Exception:
                return self.send_html(b'{"erro":"store_id/preco"}',400)
            capa_bytes=arquivos.get("capa",(None,None))[1]
            pdf_bytes=arquivos.get("arquivo",(None,None))[1]
            entrega=campos.get("entrega_store_ids") or None
            if entrega:
                try: entrega=json.dumps([int(x) for x in json.loads(entrega)])
                except Exception: return self.send_html(b'{"erro":"entrega_store_ids"}',400)
            if not entrega and not pdf_bytes:
                # permite atualizar metadados de livro já importado sem reenviar PDF
                c=db(); existe=livro_por_store(c,store_id); c.close()
                if not existe: return self.send_html(b'{"erro":"arquivo obrigatorio"}',400)
            c=db()
            autor=c.execute("SELECT * FROM autores WHERE email=?",("loja@estante.local",)).fetchone()
            if not autor:
                if PG:
                    aid=c.execute("INSERT INTO autores(nome,email,senha,pix) VALUES(?,?,?,?) RETURNING id",
                        ("Willy Wonka","loja@estante.local",hash_senha(secrets.token_urlsafe(24)),"")).fetchone()["id"]
                else:
                    aid=c.execute("INSERT INTO autores(nome,email,senha,pix) VALUES(?,?,?,?)",
                        ("Willy Wonka","loja@estante.local",hash_senha(secrets.token_urlsafe(24)),"")).lastrowid
            else:
                aid=autor["id"]
            existente=c.execute("SELECT * FROM livros WHERE store_id=?",(store_id,)).fetchone()
            ganho=float(campos["ganho"]) if campos.get("ganho") else preco
            if existente:
                c.execute("UPDATE livros SET autor_id=?,titulo=?,genero=?,sinopse=?,preco=?,ganho_venda=?,"
                          "arquivo_tipo=?,amostra_url=?,entrega_store_ids=?,status='publicado' WHERE store_id=?",
                    (aid,campos.get("titulo",""),campos.get("genero"),campos.get("sinopse"),preco,ganho,
                     campos.get("arquivo_tipo","pdf"),campos.get("amostra_url") or None,entrega,store_id))
                if capa_bytes: c.execute("UPDATE livros SET capa_bytes=? WHERE store_id=?",(capa_bytes,store_id))
                if pdf_bytes: c.execute("UPDATE livros SET pdf_bytes=?,previa_bytes=NULL WHERE store_id=?",(pdf_bytes,store_id))
                lid=existente["id"]
            else:
                vals=(aid,campos.get("titulo",""),campos.get("genero"),campos.get("faixa"),campos.get("sinopse"),
                      preco,None,None,None,capa_bytes,pdf_bytes,None,store_id,
                      campos.get("arquivo_tipo","pdf"),campos.get("amostra_url") or None,entrega,ganho)
                sql=("INSERT INTO livros(autor_id,titulo,genero,faixa,sinopse,preco,capa,pdf,previa,"
                     "capa_bytes,pdf_bytes,previa_bytes,store_id,arquivo_tipo,amostra_url,entrega_store_ids,ganho_venda,status) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'publicado')")
                if PG: lid=c.execute(sql+" RETURNING id",vals).fetchone()["id"]
                else: lid=c.execute(sql,vals).lastrowid
            c.commit(); c.close()
            return self.send_html(json.dumps({"store_id":store_id,"sistema_id":lid}).encode())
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
                      (a["id"], campos["titulo"],
                       campos.get("genero") if campos.get("genero") in GENEROS else "Outros",
                       campos.get("faixa"),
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
