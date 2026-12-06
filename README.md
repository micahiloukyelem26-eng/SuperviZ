# SuperviZ

Application en ligne pour les recruteurs : agences, assistants (équipes de jour et de nuit, salaire), pointage des arrivées et des départs, clients classés par catégorie, messages WhatsApp personnalisés.

Imaginé et conçu par Mr Micahilou KYELEM.

## Ce que fait cette première version

- Inscription et connexion des recruteurs (numéro WhatsApp + mot de passe), essai gratuit de 14 jours.
- Chaque recruteur ne voit que ses propres données.
- Plusieurs agences, chacune avec ses horaires de jour et de nuit.
- Assistants : photo, numéro, équipe, agence, salaire (visible seulement dans « Modifier »).
- Pointage des arrivées et départs (écran à ouvrir sur la tablette de l'agence), avec retards et absences sur l'Accueil.
- Clients : recherche, catégories avec couleurs (Nouveau, Occasionnel, Régulier, VIP, et les vôtres).
- Messages aux clients et aux assistants : chaque bouton ouvre WhatsApp avec le message déjà écrit.
- Mode jour / mode nuit.

Pas encore inclus : les discussions WhatsApp en direct (accès officiel WhatsApp), le lecteur d'empreinte, le paiement de l'abonnement.

## Mettre en ligne

1. Créer un dépôt **superviz** sur GitHub et y déposer tous les fichiers de ce dossier.
2. Sur Render : **New** → **Blueprint** → choisir le dépôt **superviz** → **Apply**.
   Render crée le site et sa base de données grâce au fichier `render.yaml`.
3. Attendre la fin du déploiement, puis ouvrir le lien `https://superviz-….onrender.com`.

À chaque envoi de modifications sur GitHub, Render met le site à jour tout seul.

**Attention :** la base de données gratuite de Render expire 30 jours après sa création. Avant cette date, passer la base à une formule payante pour ne pas perdre les données.

## Lancer sur un ordinateur (facultatif)

```
pip install -r requirements.txt
python app.py
```

Puis ouvrir http://localhost:5000. Sans `DATABASE_URL`, les données sont gardées dans le fichier `superviz.db`.
