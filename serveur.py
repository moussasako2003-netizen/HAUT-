
import os
import json
import sqlite3
import requests
import re
from functools import wraps
from flask import Flask, request, jsonify, send_from_directory, session
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ["HAUT_SECRET_KEY"]
from datetime import timedelta

app.config["SESSION_PERMANENT"] = True
app.permanent_session_lifetime = timedelta(days=30)
DOSSIER = os.path.join(os.path.dirname(__file__), "site")
BASE = os.path.join(os.path.dirname(__file__), "haut.db")


def connexion_db():
    db = sqlite3.connect(BASE)
    db.execute("PRAGMA foreign_keys = ON")
    return db



def initialiser_db():
    with connexion_db() as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS utilisateurs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            identifiant TEXT UNIQUE NOT NULL,
            mot_de_passe TEXT NOT NULL
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS souvenirs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            utilisateur_id INTEGER NOT NULL,
            contenu TEXT NOT NULL,
            FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id)
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS historique (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            utilisateur_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            contenu TEXT NOT NULL,
            date_creation TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id)
        )
        """)

        db.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            utilisateur_id INTEGER NOT NULL,
            titre TEXT NOT NULL DEFAULT 'Nouvelle conversation',
            date_creation TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (utilisateur_id) REFERENCES utilisateurs(id)
        )
        """)

        colonnes = [
            ligne[1] for ligne in
            db.execute("PRAGMA table_info(historique)").fetchall()
        ]

        if "conversation_id" not in colonnes:
            db.execute(
                "ALTER TABLE historique ADD COLUMN conversation_id INTEGER"
            )

        utilisateurs = db.execute("""
            SELECT DISTINCT utilisateur_id
            FROM historique
            WHERE conversation_id IS NULL
        """).fetchall()

        for (utilisateur_id,) in utilisateurs:
            curseur = db.execute(
                "INSERT INTO conversations (utilisateur_id, titre) VALUES (?, ?)",
                (utilisateur_id, "Ancienne conversation")
            )
            db.execute(
                "UPDATE historique SET conversation_id = ? "
                "WHERE utilisateur_id = ? AND conversation_id IS NULL",
                (curseur.lastrowid, utilisateur_id)
            )

def souvenirs_utilisateur(utilisateur_id):
    with connexion_db() as db:
        lignes = db.execute(
            "SELECT contenu FROM souvenirs WHERE utilisateur_id = ?",
            (utilisateur_id,)
        ).fetchall()
    return [
        ligne[0] for ligne in lignes
        if ligne[0].strip() and not ligne[0].strip().endswith(": ?")
    ]



def enregistrer_message(utilisateur_id, role, contenu):
    conversation_id = session.get("conversation_id")

    with connexion_db() as db:
        if not conversation_id:
            curseur = db.execute(
                "INSERT INTO conversations (utilisateur_id, titre) VALUES (?, ?)",
                (utilisateur_id, "Nouvelle conversation")
            )
            conversation_id = curseur.lastrowid
            session["conversation_id"] = conversation_id

        db.execute(
            "INSERT INTO historique (utilisateur_id, role, contenu, conversation_id) VALUES (?, ?, ?, ?)",
            (utilisateur_id, role, contenu, conversation_id)
        )



def reconnaitre_souvenir(question, utilisateur_id):
    regles = [
        (r"je m'appelle (.+)", "Prénom : "),
        (r"mon projet s'appelle (.+)", "Projet : "),
        (r"je préfère (.+)", "Préférence : "),
        (r"mon objectif est (.+)", "Objectif : "),
        (r"j'habite à (.+)", "Ville : "),
        (r"je vis à (.+)", "Ville : "),
        (r"je travaille comme (.+)", "Métier : "),
        (r"je suis développeur", "Métier : Développeur"),
        (r"je suis programmeur", "Métier : Programmeur"),
        (r"je suis étudiant", "Études : Étudiant"),
        (r"je rêve de (.+)", "Objectif : "),
        (r"je voudrais (.+)", "Objectif : "),
        (r"mon rêve est de (.+)", "Objectif : "),
        (r"mon métier est (.+)", "Métier : "),
        (r"j'étudie (.+)", "Études : "),
        (r"ma passion est (.+)", "Passion : "),
        (r"j'aime (.+)", "Goût : ")
    ]

    texte = question.lower().strip()
    souvenir = None
    categorie = None

    if texte.startswith("retiens que "):
        souvenir = question[11:].strip()
    else:
        for modele, prefixe in regles:
            resultat = re.search(modele, texte)
            if resultat:
                categorie = prefixe
                souvenir = prefixe + resultat.group(1).strip()
                break

    if not souvenir:
        return None

    with connexion_db() as db:
        if categorie:
            db.execute(
                "DELETE FROM souvenirs WHERE utilisateur_id = ? AND contenu LIKE ?",
                (utilisateur_id, categorie + "%")
            )

        db.execute(
            "INSERT INTO souvenirs (utilisateur_id, contenu) VALUES (?, ?)",
            (utilisateur_id, souvenir)
        )

    return souvenir


def connexion_obligatoire(fonction):
    @wraps(fonction)
    def verifier(*args, **kwargs):
        if "utilisateur_id" not in session:
            return jsonify({"erreur": "Connecte-toi d'abord."}), 401
        return fonction(*args, **kwargs)
    return verifier


@app.route("/")
def accueil():
    if "utilisateur_id" in session:
        return send_from_directory(DOSSIER, "chat.html")
    return send_from_directory(DOSSIER, "index.html")


@app.route("/<path:fichier>")
def pages(fichier):
    if fichier == "chat.html":
        if "utilisateur_id" not in session:
            return send_from_directory(DOSSIER, "index.html"), 401
        return send_from_directory(DOSSIER, "chat.html")

    if fichier in ("inscription.html", "connexion.html", "invite.html"):
        return send_from_directory(DOSSIER, fichier)

    return "Page introuvable", 404


@app.route("/api/inscription", methods=["POST"])
def inscription():
    donnees = request.get_json(silent=True) or {}
    identifiant = donnees.get("identifiant", "").strip()
    mot_de_passe = donnees.get("mot_de_passe", "")

    if len(identifiant) < 3 or len(mot_de_passe) < 8:
        return jsonify({
            "erreur": "Identifiant : 3 caractères minimum. Mot de passe : 8 minimum."
        }), 400

    try:
        with connexion_db() as db:
            db.execute(
                "INSERT INTO utilisateurs (identifiant, mot_de_passe) VALUES (?, ?)",
                (identifiant, generate_password_hash(mot_de_passe))
            )
        return jsonify({"message": "Compte créé ! Tu peux te connecter."})
    except sqlite3.IntegrityError:
        return jsonify({"erreur": "Cet identifiant existe déjà."}), 409


@app.route("/api/connexion", methods=["POST"])
def connexion():
    donnees = request.get_json(silent=True) or {}
    identifiant = donnees.get("identifiant", "").strip()
    mot_de_passe = donnees.get("mot_de_passe", "")

    with connexion_db() as db:
        utilisateur = db.execute(
            "SELECT id, mot_de_passe FROM utilisateurs WHERE identifiant = ?",
            (identifiant,)
        ).fetchone()

    if utilisateur and check_password_hash(utilisateur[1], mot_de_passe):
        session.clear()
        session.permanent = True
        session["utilisateur_id"] = utilisateur[0]
        return jsonify({"message": "Connexion réussie."})

    return jsonify({"erreur": "Identifiant ou mot de passe incorrect."}), 401

@app.route("/api/moi")
@connexion_obligatoire
def moi():
    utilisateur_id = session["utilisateur_id"]

    with connexion_db() as db:
        utilisateur = db.execute(
            "SELECT identifiant FROM utilisateurs WHERE id = ?",
            (utilisateur_id,)
        ).fetchone()

    return jsonify({"identifiant": utilisateur[0]})
@app.route("/api/deconnexion", methods=["POST"])
def deconnexion():
    session.clear()
    return jsonify({"message": "Déconnexion réussie."})


@app.route("/api/conversations")
@connexion_obligatoire
def liste_conversations():
    utilisateur_id = session["utilisateur_id"]
    with connexion_db() as db:
        lignes = db.execute(
            "SELECT id, titre, date_creation FROM conversations "
            "WHERE utilisateur_id = ? ORDER BY id DESC",
            (utilisateur_id,)
        ).fetchall()

    return jsonify([
        {"id": ligne[0], "titre": ligne[1], "date": ligne[2]}
        for ligne in lignes
    ])


@app.route("/api/conversations/nouvelle", methods=["POST"])
@connexion_obligatoire
def nouvelle_conversation():
    utilisateur_id = session["utilisateur_id"]
    with connexion_db() as db:
        curseur = db.execute(
            "INSERT INTO conversations (utilisateur_id, titre) VALUES (?, ?)",
            (utilisateur_id, "Nouvelle conversation")
        )
        conversation_id = curseur.lastrowid

    session["conversation_id"] = conversation_id
    return jsonify({"id": conversation_id})


@app.route("/api/conversations/<int:conversation_id>/ouvrir", methods=["POST"])
@connexion_obligatoire
def ouvrir_conversation(conversation_id):
    utilisateur_id = session["utilisateur_id"]

    with connexion_db() as db:
        ligne = db.execute(
            "SELECT id FROM conversations WHERE id = ? AND utilisateur_id = ?",
            (conversation_id, utilisateur_id)
        ).fetchone()

    if not ligne:
        return jsonify({"erreur": "Conversation introuvable."}), 404

    session["conversation_id"] = conversation_id
    return jsonify({"message": "Conversation ouverte."})


@app.route("/api/historique")
@connexion_obligatoire
def historique():
    utilisateur_id = session["utilisateur_id"]
    conversation_id = session.get("conversation_id")

    with connexion_db() as db:
        if not conversation_id:
            ligne = db.execute(
                "SELECT id FROM conversations WHERE utilisateur_id = ? ORDER BY id DESC LIMIT 1",
                (utilisateur_id,)
            ).fetchone()
            if ligne:
                conversation_id = ligne[0]
                session["conversation_id"] = conversation_id

        if not conversation_id:
            return jsonify([])

        lignes = db.execute(
            "SELECT role, contenu, date_creation FROM historique "
            "WHERE utilisateur_id = ? AND conversation_id = ? ORDER BY id ASC",
            (utilisateur_id, conversation_id)
        ).fetchall()

    return jsonify([
        {"role": ligne[0], "contenu": ligne[1], "date": ligne[2]}
        for ligne in lignes
    ])


@app.route("/api/chat", methods=["POST"])
@connexion_obligatoire
def discuter():
    cle = os.getenv("OPENROUTER_API_KEY")

    if not cle:
        return jsonify({"reponse": "Clé IA non configurée."}), 500

    donnees = request.get_json(silent=True) or {}
    question = donnees.get("question", "").strip()

    if not question:
        return jsonify({"reponse": "Écris une question."}), 400

    utilisateur_id = session["utilisateur_id"]
    souvenirs = souvenirs_utilisateur(utilisateur_id)
    enregistrer_message(utilisateur_id, "user", question)

    if question.lower().startswith("oublie que "):
        information = question[11:].strip().lower()
        avant = len(souvenirs)

        if information.startswith("je m'appelle "):
            valeur = information.replace("je m'appelle ", "", 1)
            souvenirs = [
                s for s in souvenirs
                if not s.lower().startswith("prénom : " + valeur)
            ]
        else:
            prefixes = [
                "je suis ", "j'habite à ", "je vis à ",
                "je travaille comme ", "mon métier est ",
                "mon projet s'appelle ", "ma passion est ",
                "j'étudie ", "je préfère ", "mon objectif est ",
                "j'aime "
            ]
            for prefixe in prefixes:
                if information.startswith(prefixe):
                    information = information[len(prefixe):].strip()
                    break

            souvenirs = [
                s for s in souvenirs if information not in s.lower()
            ]

        with connexion_db() as db:
            db.execute(
                "DELETE FROM souvenirs WHERE utilisateur_id = ?",
                (utilisateur_id,)
            )
            db.executemany(
                "INSERT INTO souvenirs (utilisateur_id, contenu) VALUES (?, ?)",
                [(utilisateur_id, s) for s in souvenirs]
            )

        if len(souvenirs) < avant:
            return jsonify({"reponse": "D'accord, j'ai oublié cette information."})
        return jsonify({"reponse": "Je n'ai pas trouvé cette information."})

    souvenir = reconnaitre_souvenir(question, utilisateur_id)
    souvenirs = souvenirs_utilisateur(utilisateur_id)

    if question.lower().strip().rstrip("?") in (
        "que sais-tu de moi",
        "que connais-tu de moi",
        "qu'est-ce que tu sais de moi"
    ):
        souvenirs = [
            s for s in souvenirs
            if s.strip() and not s.strip().endswith(": ?")
        ]
        if souvenirs:
            liste = "\n".join("- " + s for s in souvenirs)
            return jsonify({"reponse": "Voici ce que je sais de toi :\n" + liste})
        return jsonify({"reponse": "Je ne connais encore rien de toi."})

    contexte = json.dumps(souvenirs, ensure_ascii=False)

    with connexion_db() as db:
        anciens = db.execute(
            "SELECT role, contenu FROM historique "
            "WHERE utilisateur_id = ? AND conversation_id = ? ORDER BY id DESC LIMIT 11",
            (utilisateur_id, session.get("conversation_id"))
        ).fetchall()

        anciens_sujets = db.execute(
            "SELECT c.titre, h.contenu FROM historique h "
            "JOIN conversations c ON c.id = h.conversation_id "
            "WHERE h.utilisateur_id = ? AND h.conversation_id != ? "
            "AND h.role = 'user' ORDER BY h.id DESC LIMIT 8",
            (utilisateur_id, session.get("conversation_id"))
        ).fetchall()

    anciens.reverse()
    anciens_sujets.reverse()
    anciens_sujets_texte = "\\n".join(
        f"- {titre} : {contenu[:300]}"
        for titre, contenu in anciens_sujets
    )
    if not anciens_sujets_texte:
        anciens_sujets_texte = "Aucun ancien échange disponible."
    if anciens and anciens[-1] == ("user", question):
        anciens.pop()

    messages = [
        {
            "role": "system",
            "content": (
                "Tu es HAUT, assistant intelligent. "
                "Réponds simplement en français. "
                "Voici les souvenirs de cet utilisateur : " + contexte +
                "\\nVoici des anciens sujets abordés par lui dans d'autres conversations. "
                "Utilise-les seulement si cela aide à répondre :\\n"
                + anciens_sujets_texte
            )
        }
    ]

    messages.extend(
        {"role": role, "content": contenu}
        for role, contenu in anciens
    )
    messages.append({"role": "user", "content": question})

    try:
        resultat = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {cle}",
                "Content-Type": "application/json"
            },
            json={
                "model": "prime-intellect/intellect-4:free",
                "messages": messages
            },
            timeout=60
        )

        resultat.raise_for_status()
        texte = resultat.json()["choices"][0]["message"]["content"]

        if souvenir:
            texte += "\n\nJ'ai enregistré cette information dans ma mémoire."

        enregistrer_message(utilisateur_id, "assistant", texte)
        return jsonify({"reponse": texte})

    except Exception as erreur:
        print("ERREUR HAUT :", repr(erreur))
        return jsonify({
            "reponse": "Problème de connexion à mon intelligence artificielle."
        }), 500


@app.route("/api/chat-invite", methods=["POST"])
def discuter_invite():
    cle = os.getenv("OPENROUTER_API_KEY")

    if not cle:
        return jsonify({"reponse": "IA non configurée."}), 500

    donnees = request.get_json(silent=True) or {}
    question = donnees.get("question", "").strip()

    if not question:
        return jsonify({"reponse": "Écris une question."}), 400

    try:
        resultat = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {cle}",
                "Content-Type": "application/json"
            },
            json={
                "model": "prime-intellect/intellect-4:free",
                "messages": [
                    {
                        "role": "system",
                        "content": "Tu es HAUT, un assistant intelligent. Réponds simplement en français."
                    },
                    {"role": "user", "content": question}
                ]
            },
            timeout=60
        )

        resultat.raise_for_status()
        texte = resultat.json()["choices"][0]["message"]["content"]

        return jsonify({"reponse": texte})

    except Exception as erreur:
        print("ERREUR INVITÉ :", repr(erreur))
        return jsonify({
            "reponse": "Problème de connexion à mon intelligence artificielle."
        }), 500
initialiser_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))

