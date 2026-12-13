# JobHunter — Privacy policy / Politique de confidentialité

Last updated / Mise à jour : 2026-12-13

## English

JobHunter is a desktop application that runs on your computer. It has no account,
no server of its own, no advertising and no analytics.

**What stays on your computer.** Your profile, your CVs and cover letters, the
offers collected and your applications are files in a folder on your computer.
JobHunter never sends them to its author or to any third party. The API keys you
enter are encrypted with your Windows account (DPAPI).

**What JobHunter connects to, and why.**
- **Job sites and public job APIs** (company career sites, LinkedIn's public job
  pages, freehire, EURES, Arbeitsagentur…), to read job offers. The requests carry
  the search keywords from your profile, never your name or your documents.
- **APIs you enable with your own key** (Adzuna, Jooble, France Travail, USAJobs).
  The key is yours and is sent only to that API. **USAJobs** also requires the e-mail
  address you registered with it: JobHunter sends it to USAJobs, as its rules ask,
  and nowhere else.
- **Search engines, to find a company's career site** (DuckDuckGo, and the public
  Common Crawl index). The requests carry a company's name, nothing about you.
- **Public company directories** (Wikidata; in France, the SIRENE directory of
  recherche-entreprises.api.gouv.fr), only when you run `companies-import`, to list
  your country's large employers. The requests carry a country code and industry
  codes, nothing about you.
- **GitHub, or the Microsoft Store** if you installed JobHunter from it, to check for
  and download updates of JobHunter.
- **A local language model (Ollama), if you install one**, to help the assisted
  application find a form's buttons. It runs on your computer.

**What JobHunter never does.** It does not send applications on its own: the final
click is always yours. It does not store or handle website passwords. It never
connects to your mailbox: to have statuses suggested from recruiters' replies, you
export the e-mails you choose (a .mbox file or .eml files) and open them in the app;
they are read on your computer.

**Deleting your data.** Settings → « Désinstaller JobHunter… » removes the
application and sends its data folder to the Recycle Bin. If you uninstall it from
Windows instead, delete the data folder yourself (Settings → Outils → « Ouvrir le
dossier » opens it).

**Contact.** Questions: https://github.com/Grisbix/JobHunter/issues. A security
problem: see [SECURITY.md](../SECURITY.md).

## Français

JobHunter est une application de bureau qui fonctionne sur votre ordinateur. Elle
n'a ni compte, ni serveur à elle, ni publicité, ni mesure d'audience.

**Ce qui reste sur votre ordinateur.** Votre profil, vos CV et lettres de
motivation, les offres collectées et vos candidatures sont des fichiers dans un
dossier de votre ordinateur. JobHunter ne les envoie jamais à son auteur ni à un
tiers. Les clés d'API que vous saisissez sont chiffrées avec votre compte Windows
(DPAPI).

**À quoi JobHunter se connecte, et pourquoi.**
- **Sites et API publics d'offres d'emploi** (sites carrières des entreprises, pages
  publiques d'offres LinkedIn, freehire, EURES, Arbeitsagentur…), pour lire des
  offres. Les requêtes portent les mots-clés de recherche de votre profil, jamais
  votre nom ni vos documents.
- **Les API que vous activez avec votre propre clé** (Adzuna, Jooble, France Travail,
  USAJobs). La clé est la vôtre, envoyée seulement à cette API. **USAJobs** demande
  aussi l'adresse e-mail que vous lui avez donnée : JobHunter la lui envoie, comme ses
  règles l'exigent, et à personne d'autre.
- **Moteurs de recherche, pour trouver le site carrières d'une entreprise**
  (DuckDuckGo, et l'index public Common Crawl). Les requêtes portent le nom d'une
  entreprise, rien sur vous.
- **Annuaires publics d'entreprises** (Wikidata ; en France, l'annuaire SIRENE de
  recherche-entreprises.api.gouv.fr), seulement quand vous lancez `companies-import`,
  pour lister les grands employeurs de votre pays. Les requêtes portent un code de pays
  et des codes de secteur, rien sur vous.
- **GitHub, ou le Microsoft Store** si vous l'avez installé par là, pour chercher et
  télécharger les mises à jour de JobHunter.
- **Un modèle de langue local (Ollama), si vous en installez un**, pour aider la
  candidature assistée à trouver les boutons d'un formulaire. Il fonctionne sur votre
  ordinateur.

**Ce que JobHunter ne fait jamais.** Il n'envoie pas de candidature tout seul : le
clic final est toujours le vôtre. Il ne garde ni ne manipule de mots de passe de
sites. Il ne se connecte jamais à votre boîte mail : pour que des statuts soient
proposés d'après les réponses des recruteurs, vous exportez les courriels que vous
choisissez (un fichier .mbox ou des fichiers .eml) et les ouvrez dans l'application ;
ils sont lus sur votre ordinateur.

**Supprimer vos données.** Réglages → « Désinstaller JobHunter… » retire
l'application et met son dossier de données à la Corbeille. Si vous la désinstallez
depuis Windows, supprimez vous-même le dossier de données (Réglages → Outils →
« Ouvrir le dossier » l'ouvre).

**Contact.** Questions : https://github.com/Grisbix/JobHunter/issues. Un problème de
sécurité : voir [SECURITY.md](../SECURITY.md).
