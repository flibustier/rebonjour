# Architecture du serveur

Un petit **noyau** qui fait sonner le réveil, et des **fonctions** qui ajoutent le reste, un fichier chacune. Python 3.9, rien à installer (sauf pour les ordres à la maison, facultatifs).

```
  réveil ──443──►  liaison ─┐                       ┌─ météo      agenda     vacances
                            │                       ├─ train      voiture    matin
  réveil ──8080─►  flux ────┤                       ├─ voix       radios     journal
                            ├──►  reveil  ◄────────►┤
  téléphone ─8088► page ────┤    (un objet          ├─ maison     affichage  mot
                            │    par réveil)        ├─ surprises  exterieur
  vos programmes ► api ─────┘                       └─ la vôtre
                      noyau/                              fonctions/
```

## Le noyau

| Fichier | Rôle |
|---|---|
| `liaison.py` | HTTPS et Socket.IO avec le réveil. Refuse les actions qui effaceraient ses réglages |
| `sonneries.py` | Quand sonner. Rien que du calcul |
| `routines.py` | Ce qui suit chaque alarme, et de qui parle une phrase. Rien que du calcul |
| `reveil.py` | Un réveil : ses réglages, ses alarmes, sa connexion |
| `son.py` | Volume, parole, radio, routine : un seul à la fois |
| `flux.py` | Relaie les radios, et joue des bips si celle d'une alarme est en panne |
| `page.py`, `api.py` | La page web, et l'API locale |
| `serveur.py` | Ce qui est commun à tous les réveils de la maison |
| `francais.py`, `outils.py` | Heures et dates en français ; fichiers et journal |

## Les fonctions

Une fonction est une classe qui hérite de `Fonction` ([`fonctions/__init__.py`](fonctions/__init__.py)). Elle n'écrit que les méthodes dont elle a besoin :

| Pour… | Méthode |
|---|---|
| vérifier ses réglages | `verifier`, `verifier_alarme` |
| empêcher une alarme de sonner un jour donné | `muette` |
| déplacer ou annuler une sonnerie | `reveil.decider` |
| dire ou montrer quelque chose le matin | `au_matin`, avec la routine de l'alarme |
| comprendre des phrases | `phrases` |
| surveiller quelque chose | `passer`, toutes les `PAUSE` secondes |
| répondre à la page | `commandes`, `lectures`, `etat`, `capacites` |
| envoyer une notification sur le téléphone | `telephone`, `prevenir` |

**Ajouter une fonction**, c'est poser un fichier dans `fonctions/`. Le serveur le trouve tout seul :

```python
import random

from . import Fonction


class PileOuFace(Fonction):
    nom = "pile_ou_face"

    def phrases(self):
        return [(50, self.lancer_piece)]

    def lancer_piece(self, t, phrase, maintenant):
        if "pile ou face" in t:
            return random.choice(["Pile !", "Face !"]), None, None
```

## Les règles

1. **L'alarme d'abord.** Le réveil a toujours 7 jours de sonneries d'avance. Une fonction en panne est notée dans le journal et sautée. Dans le doute, l'alarme garde son heure normale.
2. **Tout ce qui part vers le réveil passe par `reveil.repondre`**, et tout ce qui s'entend par `reveil.son`.
3. **Les réglages sont ceux de la page**, enregistrés tels quels ([format](../web/README.md#for-another-server)).
4. **Une fonction sans réglage ne fait rien** : ni appel sur Internet, ni parole.

## Les fichiers gardés

```
data/
├── cert.pem, key.pem          certificat, fait au premier démarrage
├── vacances.*, feries.json    calendriers officiels
├── maison*.json               Home Assistant : appareils, clés, arrêts programmés
├── radios.json, images/       radios ajoutées sur la page
└── <numéro de série>/         un dossier par réveil
    ├── reveils.json           ses réglages. Peut se modifier à la main
    ├── reveils.json.bon       copie des derniers bons, reprise si l'autre est abîmé
    ├── reveils.json.avant-routines    réglages d'avant les routines par alarme, s'ils ont été convertis
    ├── agenda.json            ses agendas (liens secrets)
    └── sonneries.json, decisions.json, mot.json
```

## D'où vient le code

Le noyau réunit l'ancien `server/` (liaison, plusieurs réveils, radios comme sonnerie, API) et [`bonjour-pichto`](../community/bonjour-pichto/) (calcul des alarmes, son, surveillance). La plupart des fonctions sont celles de pichto.
