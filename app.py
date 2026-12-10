"""SuperviZ : application en ligne pour les recruteurs.

Gestion des agences, assistants (équipes de jour et de nuit, salaire),
pointage, clients classés par catégorie et messages WhatsApp personnalisés.
"""
import base64
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import quote

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(os.environ.get("TZ_NAME", "Africa/Ouagadougou"))
except Exception:  # pragma: no cover
    TZ = None

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or "dev-" + secrets.token_hex(16)
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("RENDER"):
    app.config["SESSION_COOKIE_SECURE"] = True
app.permanent_session_lifetime = timedelta(days=30)

DATABASE_URL = os.environ.get("DATABASE_URL", "")
IS_PG = DATABASE_URL.startswith("postgres")
if IS_PG:
    import psycopg2
    import psycopg2.extras

ESSAI_JOURS = 14
COULEURS = 8
EQUIPES = {"jour": "Équipe de jour", "nuit": "Équipe de nuit"}

# --------------------------------------------------------------------------
# Base de données (SQLite en local, PostgreSQL en ligne)
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS recruteurs (
  id {PK},
  nom TEXT NOT NULL,
  entreprise TEXT NOT NULL,
  whatsapp TEXT NOT NULL UNIQUE,
  mot_de_passe TEXT NOT NULL,
  plan TEXT NOT NULL DEFAULT 'essai',
  cree_le TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agences (
  id {PK},
  recruteur_id INTEGER NOT NULL REFERENCES recruteurs(id) ON DELETE CASCADE,
  nom TEXT NOT NULL,
  jour_arrivee TEXT NOT NULL DEFAULT '08:00',
  jour_depart TEXT NOT NULL DEFAULT '20:00',
  nuit_arrivee TEXT NOT NULL DEFAULT '20:00',
  nuit_depart TEXT NOT NULL DEFAULT '08:00'
);
CREATE TABLE IF NOT EXISTS assistants (
  id {PK},
  recruteur_id INTEGER NOT NULL REFERENCES recruteurs(id) ON DELETE CASCADE,
  agence_id INTEGER REFERENCES agences(id) ON DELETE SET NULL,
  nom TEXT NOT NULL,
  whatsapp TEXT NOT NULL DEFAULT '',
  equipe TEXT NOT NULL DEFAULT 'jour',
  salaire INTEGER NOT NULL DEFAULT 0,
  couleur INTEGER NOT NULL DEFAULT 0,
  photo TEXT
);
CREATE TABLE IF NOT EXISTS pointages (
  id {PK},
  recruteur_id INTEGER NOT NULL REFERENCES recruteurs(id) ON DELETE CASCADE,
  assistant_id INTEGER NOT NULL REFERENCES assistants(id) ON DELETE CASCADE,
  jour TEXT NOT NULL,
  arrivee TEXT,
  depart TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS pointages_unique ON pointages(assistant_id, jour);
CREATE TABLE IF NOT EXISTS categories (
  id {PK},
  recruteur_id INTEGER NOT NULL REFERENCES recruteurs(id) ON DELETE CASCADE,
  nom TEXT NOT NULL,
  couleur INTEGER NOT NULL DEFAULT 0,
  ordre INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clients (
  id {PK},
  recruteur_id INTEGER NOT NULL REFERENCES recruteurs(id) ON DELETE CASCADE,
  agence_id INTEGER REFERENCES agences(id) ON DELETE SET NULL,
  categorie_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  assistant_id INTEGER REFERENCES assistants(id) ON DELETE SET NULL,
  nom TEXT NOT NULL,
  whatsapp TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS messages (
  id {PK},
  recruteur_id INTEGER NOT NULL REFERENCES recruteurs(id) ON DELETE CASCADE,
  cible TEXT NOT NULL,
  nom TEXT NOT NULL,
  texte TEXT NOT NULL
)
"""


def get_db():
    if "db" not in g:
        if IS_PG:
            g.db = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
        else:
            g.db = sqlite3.connect(os.environ.get("SQLITE_PATH", "superviz.db"))
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _sql(sql):
    return sql.replace("?", "%s") if IS_PG else sql


def query(sql, params=(), one=False):
    cur = get_db().cursor()
    cur.execute(_sql(sql), params)
    rows = [dict(r) for r in cur.fetchall()]
    cur.close()
    if one:
        return rows[0] if rows else None
    return rows


def execute(sql, params=(), returning=False):
    db = get_db()
    cur = db.cursor()
    cur.execute(_sql(sql + (" RETURNING id" if returning else "")), params)
    new_id = cur.fetchone()["id"] if returning else None
    db.commit()
    cur.close()
    return new_id


def init_db():
    pk = "SERIAL PRIMARY KEY" if IS_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    db = get_db()
    cur = db.cursor()
    for stmt in SCHEMA.replace("{PK}", pk).split(";"):
        if stmt.strip():
            cur.execute(stmt)
    db.commit()
    cur.close()


with app.app_context():
    init_db()

# --------------------------------------------------------------------------
# Outils
# --------------------------------------------------------------------------


def maintenant():
    return datetime.now(TZ) if TZ else datetime.utcnow()


def chiffres(numero):
    return re.sub(r"\D", "", numero or "")


def lien_whatsapp(numero, texte=""):
    n = chiffres(numero)
    if not n:
        return ""
    return f"https://wa.me/{n}" + (f"?text={quote(texte)}" if texte else "")


def fcfa(n):
    return f"{int(n or 0):,}".replace(",", " ") + " FCFA"


def en_salaire(valeur):
    return int(chiffres(valeur) or 0)


def initiales(nom):
    mots = [m for m in (nom or "").split() if m]
    return ((mots[0][0] if mots else "?") + (mots[1][0] if len(mots) > 1 else "")).upper()


def prenom(nom):
    return (nom or "").split()[0] if (nom or "").split() else ""


def minutes(h):
    try:
        hh, mm = h.split(":")
        return int(hh) * 60 + int(mm)
    except Exception:
        return None


def ecart(a, b, minuit=True):
    """Écart en minutes entre deux heures (avec passage de minuit pour l'équipe de nuit)."""
    ma, mb = minutes(a), minutes(b)
    if ma is None or mb is None:
        return 0
    d = ma - mb
    if minuit:
        if d > 720:
            d -= 1440
        if d < -720:
            d += 1440
    return d


def duree(m):
    m = abs(m)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d}"


app.jinja_env.globals.update(fcfa=fcfa, initiales=initiales, EQUIPES=EQUIPES,
                             lien_whatsapp=lien_whatsapp)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def proteger_formulaires():
    if request.method == "POST":
        if not session.get("csrf") or request.form.get("csrf") != session.get("csrf"):
            abort(400)


def connexion_requise(vue):
    @wraps(vue)
    def wrapper(*args, **kwargs):
        rid = session.get("recruteur_id")
        user = query("SELECT * FROM recruteurs WHERE id = ?", (rid,), one=True) if rid else None
        if not user:
            session.pop("recruteur_id", None)
            return redirect(url_for("connexion"))
        g.user = user
        g.agences = query("SELECT * FROM agences WHERE recruteur_id = ? ORDER BY id", (user["id"],))
        sel = session.get("agence", "toutes")
        ids = {str(a["id"]) for a in g.agences}
        g.agence_id = int(sel) if str(sel) in ids else None
        g.agence = next((a for a in g.agences if a["id"] == g.agence_id), None)
        jours = ESSAI_JOURS - (maintenant().date() - datetime.fromisoformat(user["cree_le"]).date()).days
        g.essai_restant = max(0, jours)
        return vue(*args, **kwargs)
    return wrapper


def filtre_agence(alias=""):
    """Morceau de requête qui limite à l'agence choisie (ou toutes)."""
    if g.agence_id is None:
        return "", ()
    col = f"{alias}.agence_id" if alias else "agence_id"
    return f" AND {col} = ?", (g.agence_id,)


def lire_photo(fichier):
    if not fichier or not fichier.filename:
        return None
    donnees = fichier.read()
    if not (fichier.mimetype or "").startswith("image/"):
        raise ValueError("Ce fichier n'est pas une image.")
    if len(donnees) > 600 * 1024:
        raise ValueError("La photo est trop lourde (600 Ko au maximum).")
    return f"data:{fichier.mimetype};base64," + base64.b64encode(donnees).decode()


def agence_valide(valeur):
    try:
        aid = int(valeur)
    except (TypeError, ValueError):
        return g.agences[0]["id"] if g.agences else None
    return aid if any(a["id"] == aid for a in g.agences) else (g.agences[0]["id"] if g.agences else None)


# --------------------------------------------------------------------------
# Comptes : inscription, connexion
# --------------------------------------------------------------------------

MESSAGES_CLIENTS = [
    ("Bon début de semaine", "{agence} vous souhaite un excellent début de semaine, {prénom} ! Nous restons disponibles 7 jours sur 7."),
    ("Excellent week-end", "{agence} vous souhaite un excellent week-end, {prénom} !"),
    ("Bonne reprise", "{agence} vous souhaite une bonne reprise, {prénom} ! Toute l'équipe est à votre service."),
    ("Bonne fête", "{agence} vous souhaite une bonne fête, {prénom}, à vous et à toute votre famille !"),
]
MESSAGES_ASSISTANTS = [
    ("Client en attente", "Bonjour {assistant}, un client attend votre réponse. Merci de lui répondre rapidement."),
    ("Retard au pointage", "Bonjour {assistant}, vous êtes arrivé(e) en retard aujourd'hui. Merci de respecter l'heure d'arrivée."),
    ("Absence", "Bonjour {assistant}, vous n'avez pas encore pointé aujourd'hui. Merci de me prévenir."),
    ("Bravo", "Bravo {assistant} ! Très bon travail aujourd'hui. Continuez comme ça."),
]
CATEGORIES = [("Nouveau", 0), ("Occasionnel", 1), ("Régulier", 2), ("VIP", 3)]


@app.route("/")
def index():
    return redirect(url_for("accueil") if session.get("recruteur_id") else url_for("connexion"))


@app.route("/sante")
def sante():
    return "ok"


@app.route("/inscription", methods=["GET", "POST"])
def inscription():
    form = request.form
    if request.method == "POST":
        nom = form.get("nom", "").strip()
        entreprise = form.get("entreprise", "").strip()
        numero = form.get("whatsapp", "").strip()
        mdp = form.get("mot_de_passe", "")
        if not (nom and entreprise and chiffres(numero)):
            flash("Remplissez votre nom, le nom de l'agence et votre numéro WhatsApp.", "erreur")
        elif len(mdp) < 8:
            flash("Le mot de passe doit faire au moins 8 caractères.", "erreur")
        elif query("SELECT id FROM recruteurs WHERE whatsapp = ?", (chiffres(numero),), one=True):
            flash("Un compte existe déjà avec ce numéro. Connectez-vous.", "erreur")
        else:
            rid = execute(
                "INSERT INTO recruteurs (nom, entreprise, whatsapp, mot_de_passe, cree_le) VALUES (?, ?, ?, ?, ?)",
                (nom, entreprise, chiffres(numero), generate_password_hash(mdp), maintenant().date().isoformat()),
                returning=True)
            execute("INSERT INTO agences (recruteur_id, nom) VALUES (?, ?)", (rid, entreprise))
            for i, (cnom, coul) in enumerate(CATEGORIES):
                execute("INSERT INTO categories (recruteur_id, nom, couleur, ordre) VALUES (?, ?, ?, ?)", (rid, cnom, coul, i))
            for mnom, texte in MESSAGES_CLIENTS:
                execute("INSERT INTO messages (recruteur_id, cible, nom, texte) VALUES (?, 'clients', ?, ?)", (rid, mnom, texte))
            for mnom, texte in MESSAGES_ASSISTANTS:
                execute("INSERT INTO messages (recruteur_id, cible, nom, texte) VALUES (?, 'assistants', ?, ?)", (rid, mnom, texte))
            session.clear()
            session.permanent = True
            session["recruteur_id"] = rid
            flash(f"Bienvenue {prenom(nom)} ! Votre essai gratuit de {ESSAI_JOURS} jours commence.", "ok")
            return redirect(url_for("accueil"))
    return render_template("inscription.html", form=form)


@app.route("/connexion", methods=["GET", "POST"])
def connexion():
    if request.method == "POST":
        user = query("SELECT * FROM recruteurs WHERE whatsapp = ?", (chiffres(request.form.get("whatsapp")),), one=True)
        if user and check_password_hash(user["mot_de_passe"], request.form.get("mot_de_passe", "")):
            session.clear()
            session.permanent = True
            session["recruteur_id"] = user["id"]
            return redirect(url_for("accueil"))
        flash("Numéro ou mot de passe incorrect.", "erreur")
    return render_template("connexion.html")


@app.route("/deconnexion", methods=["POST"])
def deconnexion():
    session.clear()
    return redirect(url_for("connexion"))


@app.route("/agence", methods=["POST"])
@connexion_requise
def choisir_agence():
    session["agence"] = request.form.get("agence", "toutes")
    return redirect(request.form.get("retour") or url_for("accueil"))


# --------------------------------------------------------------------------
# Pointage : calcul des statuts
# --------------------------------------------------------------------------


def pointage_courant(assistant, heure):
    """Pointage du jour (ou de la nuit en cours pour l'équipe de nuit)."""
    aujourd_hui = maintenant().date()
    p = query("SELECT * FROM pointages WHERE assistant_id = ? AND jour = ?",
              (assistant["id"], aujourd_hui.isoformat()), one=True)
    if not p and assistant["equipe"] == "nuit" and minutes(heure) < 12 * 60:
        p = query("SELECT * FROM pointages WHERE assistant_id = ? AND jour = ?",
                  (assistant["id"], (aujourd_hui - timedelta(days=1)).isoformat()), one=True)
    return p


def statut(assistant, agence, heure):
    eq = assistant["equipe"]
    prevu_a = agence[f"{eq}_arrivee"] if agence else "08:00"
    prevu_d = agence[f"{eq}_depart"] if agence else "20:00"
    nuit = (minutes(prevu_a) or 0) > (minutes(prevu_d) or 0)
    p = pointage_courant(assistant, heure)
    s = {"arrivee": "—", "depart": "—", "prevu": f"{prevu_a} – {prevu_d}", "retard": 0}
    if not p or not p.get("arrivee"):
        if ecart(heure, prevu_a, nuit) > 0:
            s.update(a_txt="Pas pointé", a_ton="crit", alerte="absent")
        else:
            s.update(a_txt=f"Attendu à {prevu_a}", a_ton="off", alerte=None)
        s.update(d_txt="—", d_ton="off")
        return s
    s["arrivee"] = p["arrivee"]
    retard = ecart(p["arrivee"], prevu_a, nuit)
    if retard > 0:
        s.update(a_txt=f"Retard de {duree(retard)}", a_ton="warn", alerte="retard", retard=retard)
    else:
        s.update(a_txt="À l'heure", a_ton="ok", alerte=None)
    if p.get("depart"):
        s["depart"] = p["depart"]
        tot = ecart(p["depart"], prevu_d, nuit)
        s.update(d_txt=f"Parti {duree(tot)} tôt" if tot < 0 else "Parti à l'heure",
                 d_ton="warn" if tot < 0 else "ok")
    else:
        s.update(d_txt="Pas encore parti", d_ton="off")
    return s


def assistants_avec_statut(equipe=None):
    sql_a, par_a = filtre_agence()
    sql = "SELECT * FROM assistants WHERE recruteur_id = ?" + sql_a
    params = (g.user["id"],) + par_a
    if equipe:
        sql += " AND equipe = ?"
        params += (equipe,)
    liste = query(sql + " ORDER BY nom", params)
    heure = maintenant().strftime("%H:%M")
    agences = {a["id"]: a for a in g.agences}
    for a in liste:
        a["agence"] = agences.get(a["agence_id"])
        a["statut"] = statut(a, a["agence"], heure)
    return liste


# --------------------------------------------------------------------------
# Accueil
# --------------------------------------------------------------------------


@app.route("/accueil")
@connexion_requise
def accueil():
    assistants = assistants_avec_statut()
    presents = [a for a in assistants if a["statut"]["arrivee"] != "—"]
    alertes = [a for a in assistants if a["statut"].get("alerte")]
    alertes.sort(key=lambda a: (a["statut"]["alerte"] != "absent", -a["statut"]["retard"]))
    sql_a, par_a = filtre_agence()
    nb_clients = query("SELECT COUNT(*) AS n FROM clients WHERE recruteur_id = ?" + sql_a,
                       (g.user["id"],) + par_a, one=True)["n"]
    modeles = {m["nom"]: m["texte"] for m in query(
        "SELECT nom, texte FROM messages WHERE recruteur_id = ? AND cible = 'assistants'", (g.user["id"],))}
    for a in alertes:
        cle = "Absence" if a["statut"]["alerte"] == "absent" else "Retard au pointage"
        texte = modeles.get(cle, "Bonjour {assistant}, merci de me rappeler.")
        a["rappel"] = lien_whatsapp(a["whatsapp"], texte.replace("{assistant}", prenom(a["nom"])))
    cartes = []
    if g.agence_id is None and len(g.agences) > 1:
        for ag in g.agences:
            membres = [a for a in assistants if a["agence_id"] == ag["id"]]
            cartes.append({
                "agence": ag, "total": len(membres),
                "presents": sum(1 for a in membres if a["statut"]["arrivee"] != "—"),
                "retards": sum(1 for a in membres if a["statut"].get("alerte") == "retard"),
                "absents": sum(1 for a in membres if a["statut"].get("alerte") == "absent"),
            })
    equipes = {eq: [a for a in assistants if a["equipe"] == eq] for eq in EQUIPES}
    return render_template("accueil.html", assistants=assistants, presents=presents, alertes=alertes,
                           nb_clients=nb_clients, cartes=cartes, equipes=equipes,
                           date=maintenant())


# --------------------------------------------------------------------------
# Agences et horaires
# --------------------------------------------------------------------------


HEURE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@app.route("/agences", methods=["GET", "POST"])
@connexion_requise
def agences():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "ajouter":
            nom = request.form.get("nom", "").strip()
            if nom:
                execute("INSERT INTO agences (recruteur_id, nom) VALUES (?, ?)", (g.user["id"], nom))
                flash(f"Agence « {nom} » ajoutée.", "ok")
        elif action == "modifier":
            aid = agence_valide(request.form.get("id"))
            champs = [request.form.get(k, "") for k in ("jour_arrivee", "jour_depart", "nuit_arrivee", "nuit_depart")]
            nom = request.form.get("nom", "").strip()
            if nom and all(HEURE.match(c) for c in champs):
                execute("UPDATE agences SET nom = ?, jour_arrivee = ?, jour_depart = ?, nuit_arrivee = ?, nuit_depart = ? "
                        "WHERE id = ? AND recruteur_id = ?", (nom, *champs, aid, g.user["id"]))
                flash("Agence enregistrée.", "ok")
            else:
                flash("Vérifiez le nom et les heures (format 08:00).", "erreur")
        elif action == "supprimer":
            aid = agence_valide(request.form.get("id"))
            if len(g.agences) > 1:
                execute("DELETE FROM agences WHERE id = ? AND recruteur_id = ?", (aid, g.user["id"]))
                if session.get("agence") == str(aid):
                    session["agence"] = "toutes"
                flash("Agence supprimée.", "ok")
            else:
                flash("Gardez au moins une agence.", "erreur")
        return redirect(url_for("agences"))
    return render_template("agences.html")


# --------------------------------------------------------------------------
# Assistants
# --------------------------------------------------------------------------


def trouver_assistant(aid):
    a = query("SELECT * FROM assistants WHERE id = ? AND recruteur_id = ?", (aid, g.user["id"]), one=True)
    if not a:
        abort(404)
    return a


@app.route("/assistants")
@connexion_requise
def assistants():
    equipe = request.args.get("equipe", "jour")
    if equipe not in EQUIPES:
        equipe = "jour"
    tous = assistants_avec_statut()
    compte = {eq: sum(1 for a in tous if a["equipe"] == eq) for eq in EQUIPES}
    liste = [a for a in tous if a["equipe"] == equipe]
    return render_template("assistants.html", liste=liste, equipe=equipe, compte=compte)


def formulaire_assistant(a=None):
    f = request.form
    nom = f.get("nom", "").strip()
    if not nom:
        raise ValueError("Indiquez le nom de l'assistant.")
    photo = lire_photo(request.files.get("photo"))
    if f.get("retirer_photo"):
        photo = ""
    return {
        "nom": nom,
        "whatsapp": f.get("whatsapp", "").strip(),
        "equipe": f.get("equipe") if f.get("equipe") in EQUIPES else "jour",
        "salaire": en_salaire(f.get("salaire")),
        "agence_id": agence_valide(f.get("agence_id")),
        "photo": photo,
    }


@app.route("/assistants/nouveau", methods=["GET", "POST"])
@connexion_requise
def assistant_nouveau():
    if request.method == "POST":
        try:
            d = formulaire_assistant()
            nb = query("SELECT COUNT(*) AS n FROM assistants WHERE recruteur_id = ?", (g.user["id"],), one=True)["n"]
            aid = execute("INSERT INTO assistants (recruteur_id, agence_id, nom, whatsapp, equipe, salaire, couleur, photo) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (g.user["id"], d["agence_id"], d["nom"], d["whatsapp"], d["equipe"], d["salaire"],
                           nb % COULEURS, d["photo"] or None), returning=True)
            flash(f"{d['nom']} a été ajouté(e).", "ok")
            return redirect(url_for("assistant_fiche", aid=aid))
        except ValueError as e:
            flash(str(e), "erreur")
    vide = {"nom": "", "whatsapp": "", "equipe": request.args.get("equipe", "jour"), "salaire": 0,
            "agence_id": g.agence_id or (g.agences[0]["id"] if g.agences else None), "photo": None, "couleur": 0}
    return render_template("assistant_form.html", a=vide, nouveau=True)


@app.route("/assistants/<int:aid>")
@connexion_requise
def assistant_fiche(aid):
    a = trouver_assistant(aid)
    agence = next((x for x in g.agences if x["id"] == a["agence_id"]), None)
    a["statut"] = statut(a, agence, maintenant().strftime("%H:%M"))
    historique = query("SELECT * FROM pointages WHERE assistant_id = ? ORDER BY jour DESC LIMIT 14", (aid,))
    clients = query("SELECT c.*, k.nom AS cat_nom, k.couleur AS cat_couleur FROM clients c "
                    "LEFT JOIN categories k ON k.id = c.categorie_id "
                    "WHERE c.recruteur_id = ? AND c.assistant_id = ? ORDER BY c.nom", (g.user["id"], aid))
    return render_template("assistant_fiche.html", a=a, agence=agence, historique=historique, clients=clients)


@app.route("/assistants/<int:aid>/modifier", methods=["GET", "POST"])
@connexion_requise
def assistant_modifier(aid):
    a = trouver_assistant(aid)
    if request.method == "POST":
        try:
            d = formulaire_assistant(a)
            photo = a["photo"] if d["photo"] is None else (d["photo"] or None)
            execute("UPDATE assistants SET nom = ?, whatsapp = ?, equipe = ?, salaire = ?, agence_id = ?, photo = ? "
                    "WHERE id = ? AND recruteur_id = ?",
                    (d["nom"], d["whatsapp"], d["equipe"], d["salaire"], d["agence_id"], photo, aid, g.user["id"]))
            flash("Informations enregistrées.", "ok")
            return redirect(url_for("assistant_fiche", aid=aid))
        except ValueError as e:
            flash(str(e), "erreur")
    return render_template("assistant_form.html", a=a, nouveau=False)


@app.route("/assistants/<int:aid>/supprimer", methods=["POST"])
@connexion_requise
def assistant_supprimer(aid):
    a = trouver_assistant(aid)
    execute("DELETE FROM assistants WHERE id = ? AND recruteur_id = ?", (aid, g.user["id"]))
    flash(f"{a['nom']} a été retiré(e).", "ok")
    return redirect(url_for("assistants", equipe=a["equipe"]))


# --------------------------------------------------------------------------
# Pointage (en attendant le lecteur d'empreinte)
# --------------------------------------------------------------------------


@app.route("/pointage")
@connexion_requise
def pointage():
    return render_template("pointage.html", equipes={eq: assistants_avec_statut(eq) for eq in EQUIPES},
                           heure=maintenant().strftime("%H:%M"))


@app.route("/pointage/<int:aid>/<action>", methods=["POST"])
@connexion_requise
def pointer(aid, action):
    a = trouver_assistant(aid)
    heure = maintenant().strftime("%H:%M")
    jour = maintenant().date().isoformat()
    if action == "arrivee":
        if query("SELECT id FROM pointages WHERE assistant_id = ? AND jour = ?", (aid, jour), one=True):
            flash(f"{a['nom']} a déjà pointé son arrivée aujourd'hui.", "erreur")
        else:
            execute("INSERT INTO pointages (recruteur_id, assistant_id, jour, arrivee) VALUES (?, ?, ?, ?)",
                    (g.user["id"], aid, jour, heure))
            flash(f"Arrivée de {a['nom']} enregistrée à {heure}.", "ok")
    elif action == "depart":
        p = pointage_courant(a, heure)
        if not p or not p.get("arrivee"):
            flash(f"{a['nom']} n'a pas encore pointé son arrivée.", "erreur")
        elif p.get("depart"):
            flash(f"Le départ de {a['nom']} est déjà enregistré.", "erreur")
        else:
            execute("UPDATE pointages SET depart = ? WHERE id = ?", (heure, p["id"]))
            flash(f"Départ de {a['nom']} enregistré à {heure}.", "ok")
    return redirect(request.form.get("retour") or url_for("pointage"))


# --------------------------------------------------------------------------
# Clients et catégories
# --------------------------------------------------------------------------


def categories_du_compte():
    return query("SELECT * FROM categories WHERE recruteur_id = ? ORDER BY ordre, id", (g.user["id"],))


@app.route("/clients")
@connexion_requise
def clients():
    q = request.args.get("q", "").strip()
    cat = request.args.get("cat", "")
    sql_a, par_a = filtre_agence("c")
    base = ("FROM clients c LEFT JOIN categories k ON k.id = c.categorie_id "
            "LEFT JOIN assistants s ON s.id = c.assistant_id WHERE c.recruteur_id = ?" + sql_a)
    params = (g.user["id"],) + par_a
    cats = categories_du_compte()
    comptes = {r["categorie_id"]: r["n"] for r in query(
        "SELECT c.categorie_id, COUNT(*) AS n " + base + " GROUP BY c.categorie_id", params)}
    total = sum(comptes.values())
    if q:
        base += " AND (LOWER(c.nom) LIKE ? OR c.whatsapp LIKE ?)"
        params += (f"%{q.lower()}%", f"%{chiffres(q) or q}%")
    if cat.isdigit():
        base += " AND c.categorie_id = ?"
        params += (int(cat),)
    liste = query("SELECT c.*, k.nom AS cat_nom, k.couleur AS cat_couleur, s.nom AS ass_nom, s.couleur AS ass_couleur "
                  + base + " ORDER BY c.nom", params)
    return render_template("clients.html", liste=liste, cats=cats, comptes=comptes, total=total, q=q, cat=cat)


def formulaire_client():
    f = request.form
    nom = f.get("nom", "").strip()
    if not nom:
        raise ValueError("Indiquez le nom du client.")
    cats = {c["id"] for c in categories_du_compte()}
    ass = {a["id"] for a in query("SELECT id FROM assistants WHERE recruteur_id = ?", (g.user["id"],))}
    cid = int(f.get("categorie_id")) if (f.get("categorie_id") or "").isdigit() else None
    aid = int(f.get("assistant_id")) if (f.get("assistant_id") or "").isdigit() else None
    return {"nom": nom, "whatsapp": f.get("whatsapp", "").strip(),
            "categorie_id": cid if cid in cats else None,
            "assistant_id": aid if aid in ass else None,
            "agence_id": agence_valide(f.get("agence_id"))}


def options_client():
    return {"cats": categories_du_compte(),
            "assistants": query("SELECT id, nom FROM assistants WHERE recruteur_id = ? ORDER BY nom", (g.user["id"],))}


@app.route("/clients/nouveau", methods=["GET", "POST"])
@connexion_requise
def client_nouveau():
    if request.method == "POST":
        try:
            d = formulaire_client()
            execute("INSERT INTO clients (recruteur_id, agence_id, categorie_id, assistant_id, nom, whatsapp) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (g.user["id"], d["agence_id"], d["categorie_id"], d["assistant_id"], d["nom"], d["whatsapp"]))
            flash(f"{d['nom']} a été ajouté(e).", "ok")
            return redirect(url_for("clients"))
        except ValueError as e:
            flash(str(e), "erreur")
    vide = {"nom": "", "whatsapp": "", "categorie_id": None, "assistant_id": None,
            "agence_id": g.agence_id or (g.agences[0]["id"] if g.agences else None)}
    return render_template("client_form.html", c=vide, nouveau=True, **options_client())


@app.route("/clients/<int:cid>/modifier", methods=["GET", "POST"])
@connexion_requise
def client_modifier(cid):
    c = query("SELECT * FROM clients WHERE id = ? AND recruteur_id = ?", (cid, g.user["id"]), one=True)
    if not c:
        abort(404)
    if request.method == "POST":
        try:
            d = formulaire_client()
            execute("UPDATE clients SET nom = ?, whatsapp = ?, categorie_id = ?, assistant_id = ?, agence_id = ? "
                    "WHERE id = ? AND recruteur_id = ?",
                    (d["nom"], d["whatsapp"], d["categorie_id"], d["assistant_id"], d["agence_id"], cid, g.user["id"]))
            flash("Client enregistré.", "ok")
            return redirect(url_for("clients"))
        except ValueError as e:
            flash(str(e), "erreur")
    return render_template("client_form.html", c=c, nouveau=False, **options_client())


@app.route("/clients/<int:cid>/supprimer", methods=["POST"])
@connexion_requise
def client_supprimer(cid):
    execute("DELETE FROM clients WHERE id = ? AND recruteur_id = ?", (cid, g.user["id"]))
    flash("Client supprimé.", "ok")
    return redirect(url_for("clients"))


@app.route("/categories", methods=["GET", "POST"])
@connexion_requise
def categories():
    if request.method == "POST":
        action = request.form.get("action")
        coul = request.form.get("couleur", "0")
        coul = int(coul) % COULEURS if coul.isdigit() else 0
        nom = request.form.get("nom", "").strip()
        if action == "ajouter" and nom:
            n = len(categories_du_compte())
            execute("INSERT INTO categories (recruteur_id, nom, couleur, ordre) VALUES (?, ?, ?, ?)",
                    (g.user["id"], nom, coul, n))
            flash(f"Catégorie « {nom} » ajoutée.", "ok")
        elif action == "modifier" and nom:
            execute("UPDATE categories SET nom = ?, couleur = ? WHERE id = ? AND recruteur_id = ?",
                    (nom, coul, request.form.get("id"), g.user["id"]))
            flash("Catégorie enregistrée.", "ok")
        elif action == "supprimer":
            execute("DELETE FROM categories WHERE id = ? AND recruteur_id = ?", (request.form.get("id"), g.user["id"]))
            flash("Catégorie supprimée. Ses clients n'ont plus de catégorie.", "ok")
        return redirect(url_for("categories"))
    return render_template("categories.html", cats=categories_du_compte())


# --------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------


def trouver_message(mid):
    m = query("SELECT * FROM messages WHERE id = ? AND recruteur_id = ?", (mid, g.user["id"]), one=True)
    if not m:
        abort(404)
    return m


@app.route("/messages")
@connexion_requise
def messages():
    cible = request.args.get("cible", "clients")
    if cible not in ("clients", "assistants"):
        cible = "clients"
    liste = query("SELECT * FROM messages WHERE recruteur_id = ? AND cible = ? ORDER BY id", (g.user["id"], cible))
    return render_template("messages.html", liste=liste, cible=cible)


@app.route("/messages/nouveau", methods=["GET", "POST"])
@app.route("/messages/<int:mid>/modifier", methods=["GET", "POST"])
@connexion_requise
def message_form(mid=None):
    m = trouver_message(mid) if mid else {"nom": "", "texte": "", "cible": request.args.get("cible", "clients")}
    if m["cible"] not in ("clients", "assistants"):
        m["cible"] = "clients"
    if request.method == "POST":
        nom = request.form.get("nom", "").strip()
        texte = request.form.get("texte", "").strip()
        if not (nom and texte):
            flash("Donnez un nom et un texte au message.", "erreur")
        elif mid:
            execute("UPDATE messages SET nom = ?, texte = ? WHERE id = ? AND recruteur_id = ?", (nom, texte, mid, g.user["id"]))
            flash("Message enregistré.", "ok")
            return redirect(url_for("messages", cible=m["cible"]))
        else:
            execute("INSERT INTO messages (recruteur_id, cible, nom, texte) VALUES (?, ?, ?, ?)",
                    (g.user["id"], m["cible"], nom, texte))
            flash("Message enregistré.", "ok")
            return redirect(url_for("messages", cible=m["cible"]))
        m = dict(m, nom=nom, texte=texte)
    return render_template("message_form.html", m=m, nouveau=mid is None)


@app.route("/messages/<int:mid>/supprimer", methods=["POST"])
@connexion_requise
def message_supprimer(mid):
    m = trouver_message(mid)
    execute("DELETE FROM messages WHERE id = ? AND recruteur_id = ?", (mid, g.user["id"]))
    flash("Message supprimé.", "ok")
    return redirect(url_for("messages", cible=m["cible"]))


def personnaliser(texte, nom):
    return (texte.replace("{prénom}", prenom(nom)).replace("{prenom}", prenom(nom))
            .replace("{assistant}", prenom(nom)).replace("{agence}", g.user["entreprise"]))


@app.route("/messages/<int:mid>/envoyer")
@connexion_requise
def message_envoyer(mid):
    m = trouver_message(mid)
    dest = request.args.get("dest", "")
    sql_a, par_a = filtre_agence()
    destinataires = []
    if m["cible"] == "clients":
        cats = categories_du_compte()
        tous = query("SELECT * FROM clients WHERE recruteur_id = ?" + sql_a + " ORDER BY nom", (g.user["id"],) + par_a)
        choix_cats = [int(x) for x in request.args.getlist("cat") if x.isdigit()]
        if dest == "un" and request.args.get("id", "").isdigit():
            destinataires = [c for c in tous if c["id"] == int(request.args["id"])]
        elif dest == "cat":
            destinataires = [c for c in tous if c["categorie_id"] in choix_cats]
        elif dest == "tous":
            destinataires = tous
        options = {"cats": cats, "personnes": tous, "choix_cats": choix_cats}
    else:
        tous = query("SELECT * FROM assistants WHERE recruteur_id = ?" + sql_a + " ORDER BY nom", (g.user["id"],) + par_a)
        if dest == "un" and request.args.get("id", "").isdigit():
            destinataires = [a for a in tous if a["id"] == int(request.args["id"])]
        elif dest == "equipe":
            destinataires = [a for a in tous if a["equipe"] == request.args.get("equipe")]
        elif dest == "tous":
            destinataires = tous
        options = {"personnes": tous}
    for d in destinataires:
        d["texte"] = personnaliser(m["texte"], d["nom"])
        d["lien"] = lien_whatsapp(d["whatsapp"], d["texte"])
    apercu = personnaliser(m["texte"], destinataires[0]["nom"] if destinataires else "Seydou Bationo")
    return render_template("message_envoyer.html", m=m, dest=dest, destinataires=destinataires,
                           apercu=apercu, args=request.args, **options)


# --------------------------------------------------------------------------
# Abonnement
# --------------------------------------------------------------------------

FORMULES = [
    {"nom": "Essentiel", "prix": 10000, "texte": "Pour démarrer avec une petite équipe.",
     "plus": ["Jusqu'à 5 assistants", "1 agence", "Clients et catégories", "Messages personnalisés"]},
    {"nom": "Pro", "prix": 25000, "texte": "Le plus complet pour une agence active.", "choisi": True,
     "plus": ["Jusqu'à 15 assistants", "Jusqu'à 3 agences", "Pointage jour et nuit", "Rappels aux assistants"]},
    {"nom": "Entreprise", "prix": 50000, "texte": "Pour les réseaux de plusieurs agences.",
     "plus": ["Assistants illimités", "Agences illimitées", "Toutes les fonctions Pro", "Accompagnement prioritaire"]},
]


@app.route("/abonnement")
@connexion_requise
def abonnement():
    return render_template("abonnement.html", formules=FORMULES)


@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="favicon.svg"))


def page_erreur(titre, texte, code):
    try:
        return render_template("erreur.html", titre=titre, texte=texte), code
    except Exception:
        app.logger.exception("Impossible d'afficher la page d'erreur")
        return f"<h1>{titre}</h1><p>{texte}</p>", code


@app.errorhandler(404)
def introuvable(_e):
    return page_erreur("Page introuvable", "Cette page n'existe pas ou a été supprimée.", 404)


@app.errorhandler(400)
def requete_invalide(_e):
    return page_erreur("Action refusée", "La page a expiré. Revenez en arrière, rechargez la page et réessayez.", 400)


@app.errorhandler(500)
def erreur_interne(_e):
    return page_erreur("Un problème est survenu", "Réessayez dans un instant. Si ça recommence, prévenez le support.", 500)


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
