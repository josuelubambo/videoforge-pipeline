# Plan d’écoute des cinq candidates Kokoro

Lecture du 2026-11-18. Ce plan prépare le LOT 0B. Il ne le lance pas. Aucun WAV n’est généré ici. Aucune candidate n’est qualifiée. Aucune vidéo n’est approuvée. `validated_by_ear` n’est écrit nulle part.

Politique retenue, appliquée telle quelle :

1. Plusieurs voix Kokoro sont obligatoires d’une vidéo à l’autre.
2. Le cycle des voix acceptées à l’écoute est déterministe.
3. La rotation suit la voix effective des Shorts acceptés.
4. Après un repli Piper, on reprend après la dernière Kokoro acceptée.
5. Une vidéo ne change pas de voix.
6. Un échec fait recommencer toute la narration avec la voix de repli.
7. L’écoute d’un WAV qualifie une candidate. Seule l’écoute du MP4 final approuve la vidéo.
8. `validated_by_ear` n’est jamais automatique.
9. `phoneme_adapter_unqualified` et `phoneme_adapter_missing` restent deux codes.
10. Aucun pilote multivoix tant que trois voix Kokoro distinctes ne sont pas qualifiées.

Porte déjà écrite dans le code et dans le contrat : durée 20 à 24 s, divulgation lisible dès la première image, début parlé au plus tard à 3 s, rappel visuel pendant le CTA. Ce plan ne prétend pas que ces portes sont tenues.

## Notes publiques Kokoro

Source unique : https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md (même texte que https://huggingface.co/hexgrad/Kokoro-82M/raw/main/VOICES.md), section American English. `lang_code='a'` dans misaki[en], repli espeak-ng `en-us`.

La page dit que les notes estiment la qualité et la quantité des données d’entraînement, et que le jugement subjectif varie d’une personne à l’autre. HH = de 10 h inclus à moins de 100 h. H = de 1 h inclus à moins de 10 h. Les préfixes SHA256 sont ceux publiés sur la page. Ils ne sont pas une empreinte de fichier local.

| voice_id | Cible | Durée d’entraînement | Note | Préfixe SHA256 | Colonne CC BY |
|---|---|---|---|---|---|
| `af_heart` | cellule vide | cellule vide | **A** | `0ab5709b` | vide |
| `af_bella` | **A** | **HH** | **A-** | `8cb64e02` | vide |
| `af_sarah` | B | H | **C+** | `49bd364e` | vide |
| `am_michael` | B | H | **C+** | `9a443b79` | vide |
| `am_adam` | **D** | H | **F+** | `ced7e284` | vide |

Faiblesse écrite sur la même page : énoncés courts, surtout sous 10 à 20 jetons. Zone favorable : 100 à 200 jetons sur environ 500. Au-dessus d’environ 400 jetons, le modèle précipite. Un Short de 20 à 24 s tombe entre ces deux extrêmes. L’écoute couvre donc un énoncé très court et un énoncé de la longueur d’un Short.

`am_adam` (F+) reste dans la série. La note publique ne la qualifie pas et ne la disqualifie pas. Seule l’oreille du propriétaire le fait. La feuille de score ne montre pas ces notes. Elles sont lues après le verrouillage des notes d’écoute, pour comparer, pas pour décider.

Présence des cinq clés dans `voices-v1.0.bin` : non établie dans cette note. Si Codex trouve une clé absente, cette candidate sort de la série avant génération, avec la raison `voice_key_absent`. On ne la remplace pas par une autre voix hors liste.

## Ce que le LOT 0B générera, et rien avant

Environnement isolé, plus tard, sur GO séparé. Une seule voix par fichier. Moteur `kokoro`. Vitesse `1.0`. Langue du chemin actuel : `en-us`, texte orthographique, `is_phonemes` faux. C’est le chemin que `tools/vf_tts.py` utilise aujourd’hui (texte brut vers `Kokoro.create`). Le premier passage doit faire entendre ce chemin, pas un lexique déjà substitué.

Cinq voix, trois textes, quinze WAV. Même texte octet pour octet d’une voix à l’autre. Même fichier modèle pour les quinze. Pas de Piper dans cette série. Pas de musique. Pas de MP4.

Noms de fichier aveugles `C01.wav` à `C15.wav`. L’ordre de génération est mélangé une fois, avec une graine écrite dans le scellé. Le propriétaire reçoit les WAV et la feuille. Il ne reçoit pas le tableau voix / code tant que ses notes sont signées.

Le scellé, écrit par l’opérateur du LOT 0B et non ouvert pendant l’écoute, contient pour chaque code : `voice_id`, moteur, nom du modèle, version du paquet, empreinte SHA-256 du modèle, empreinte SHA-256 du WAV, texte (A, B ou C), vitesse, date de génération. L’empreinte se calcule à la génération. Elle n’existe pas encore.

## Textes d’essai

Anglais des États-Unis. Orthographe des marques telle qu’elle doit être dite et, plus tard, écrite. Aucune promesse hors de ces phrases. Les marques sont des noms réels cités pour l’épreuve de prononciation : Acme Precision, VeroCore, KOVA, VeloPack, LumenStand, KovaDesk, VeloxLab, Nexa, Qubo.

### Texte A — énoncé court

Une phrase, le cas faible documenté par `VOICES.md`.

```
Acme Precision Instant Read Precision Timer.
```

### Texte B — divulgation seule

Phrase gelée, isolée, pour juger son intelligibilité hors du reste.

```
Disclosure: This demo contains partner links.
```

### Texte C — narration de longueur Short

55 mots. À un débit d’environ 150 mots par minute, cela dure environ 22 s. Le débit réel au facteur `1.0` sera mesuré. On ne le devine pas. La phrase de divulgation est en tête, parce que le Short doit la dire au plus tard à 3 s. Chiffres et unités sont dans le texte : 3 secondes, 0,5 degré Fahrenheit, 12 ounces, 12 grams.

```
Disclosure: This demo contains partner links. The Acme Precision probe answers in 3 seconds, within 0.5 degrees Fahrenheit. VeroCore and VeloxLab are skincare, not tools. KOVA is a gel bait station. VeloPack, LumenStand, and KovaDesk are three bottles. A Nexa lamp and an Qubo scale use 12 ounces, not 12 grams.
```

Le texte C est celui qui peut, plus tard, servir de narration complète d’un essai. Sa durée WAV, pauses incluses selon le pipeline, devra entrer dans 20 à 24 s avant qu’un MP4 de pilote soit même proposé. Une candidate peut rester inutilisable si aucune vitesse de l'intervalle déjà codé, 0,9 à 1,15, ne fait tenir ce texte dans la porte. On le note. On n’abaisse pas la porte. Le cas historique Piper à 19,44 s reste hors porte.

## Protocole à l’aveugle

Auditeur : le propriétaire, une personne. Pas un script, pas une note `VOICES.md`, pas `qa.ok`.

1. Casque, pièce calme, fichiers `C01` à `C15` dans l’ordre des noms, sans autre étiquette.
2. Une première écoute de chaque fichier, sans retour arrière. Note immédiate sur la grille.
3. Au plus deux réécoutes par fichier, seulement pour une case laissée vide ou pour une marque douteuse.
4. Les neuf marques et la phrase de divulgation sont cochées mot à mot sur le texte C et, pour Acme Precision, sur le texte A. La divulgation est aussi cochée sur le texte B.
5. Le propriétaire signe la feuille : nom, date, mention « notes verrouillées avant ouverture du scellé ».
6. Ensuite seulement, ouverture du scellé. Les notes publiques Kokoro sont lues à ce moment.
7. Le propriétaire écrit alors, à la main, pour chaque `voice_id` : `qualified`, `rejected`, ou `deferred`. Un total au-dessus des seuils sans cette ligne reste `pending_human`.

Fatigue : après les trois fichiers d’une même voix, une fois le scellé ouvert, le propriétaire ajoute une note de fatigue de session. La note aveugle de fatigue, elle, est donnée par fichier pendant l’écoute, à la question : « J’accepte cette voix sur la vidéo suivante. »

## Grille et seuils

Chaque axe va de 1 à 5. 5 est le meilleur. Pour la fatigue, 5 signifie aucune fatigue.

| Axe | 5 | 3 | 1 |
|---|---|---|---|
| Naturel | Parole proche d’une personne, sans timbre synthétique gênant | Écoute possible, timbre artificiel perceptible | Voix inutilisable, artefacts constants |
| Intelligibilité | Chaque mot du texte est compris au premier passage | Un mot à relire, le sens tient | Une phrase entière à deviner |
| Prononciation des marques | Les neuf noms et Acme Precision sont justes | Une ou deux marques approximatives, encore reconnaissables | Une marque méconnaissable, ou trois marques fausses |
| Débit | Rythme stable, ni précipité ni traîné. Le texte C peut vivre dans 20 à 24 s | Rythme acceptable, durée du texte C à la limite de la porte | Précipitation, trou, ou durée incompatible avec 20 à 24 s dans l’intervalle de vitesse 0,9 à 1,15 |
| Fatigue | Acceptable sur une série de Shorts | Acceptable sur une vidéo, lassant au-delà | Rejet à la deuxième écoute |

Seuils pour qu’une candidate soit **proposée** à la qualification. Ils sont nécessaires. Ils ne suffisent pas.

- Naturel ≥ 4 sur le texte C, et ≥ 3 sur le texte A. Le texte A est le cas faible publié. Un échec isolé du texte A se note. Il ne qualifie pas la voix à lui seul, et il ne l’élimine que si le propriétaire le décide.
- Intelligibilité ≥ 4 sur A, B et C.
- La phrase de divulgation, textes B et C, est comprise au premier passage. Sinon la voix est `rejected` pour ce usage, quel que soit le reste.
- Prononciation des marques ≥ 4 sur le texte C, et au plus deux marques en écart acceptable. Une troisième marque fausse reproduit la règle déjà en vigueur : réécriture, pas d’accumulation d’écarts.
- Débit ≥ 4 sur le texte C.
- Fatigue aveugle ≥ 4 sur le texte C.

`am_adam` passe par les mêmes seuils. F+ n’est pas un zéro automatique.

## Enregistrement

Une ligne par WAV, plus une ligne de décision par voix. Le champ `validated_by_ear` est absent de ces lignes. Le poser ici serait une erreur de porte : le WAV qualifie la candidate, le MP4 approuve la vidéo.

| Champ | Contenu |
|---|---|
| `sample_code` | `C01` … `C15` pendant l’aveugle, conservé ensuite |
| `voice_id` | rempli à l’ouverture du scellé : `af_heart`, `af_bella`, `af_sarah`, `am_michael`, `am_adam` |
| `engine` | `kokoro` |
| `model` | nom du fichier, `kokoro-v1.0.onnx` |
| `model_sha256` | empreinte du fichier modèle qui a synthétisé |
| `model_release` | `model-files-v1.0` ou `model-files-v1.1` si l’empreinte égale la publication, sinon `UNKNOWN` |
| `package` | version réelle de `kokoro-onnx` dans l’environnement isolé |
| `speed` | `1.0` pour cette série |
| `text_id` | `A`, `B` ou `C` |
| `wav_sha256` | empreinte du WAV écouté |
| `wav_duration_s` | durée mesurée |
| `listener` | nom du propriétaire, écrit par lui |
| `date` | date de l’écoute, ISO `YYYY-MM-DD` |
| `scores` | les cinq axes |
| `brands` | pour chaque marque : `ok`, `acceptable`, `refused`, et la forme entendue si ce n’est pas `ok` |
| `candidate_status` | `pending_human`, puis `qualified`, `rejected` ou `deferred` |
| `decision_sentence` | phrase signée. Exemple attendu : « J’ai écouté les WAV de af_bella et je qualifie cette candidate. » |

Un WAV différent, un autre modèle, une autre vitesse ou un texte retouché invalide la ligne. On ne recopie pas l’ancienne décision.

## Marques mal prononcées

Le premier passage est orthographique. Il sert à entendre le G2P réellement branché (phonemizer et espeak-ng dans le paquet `kokoro-onnx` 0.6.1, pas misaki, tant que le wheel du LOT 0B n’a pas prouvé un autre tokenizer).

Pour chaque marque `refused` ou `acceptable` :

| Champ du lexique | Rôle |
|---|---|
| `spelling` | graphie approuvée, celle des sous-titres |
| `heard` | ce que le propriétaire a entendu |
| `phonemes` | substitution, dans l’alphabet du tokenizer qualifié, vide tant qu’elle n’est pas écrite |
| `approved_by` | nom et date, après écoute du WAV substitué |
| `status` | `open` tant que l’écoute de la substitution n’a pas eu lieu |

Traitement :

1. La graphie approuvée reste dans l’ASS. Les phonèmes n’y entrent pas.
2. Une marque `refused` bloque tout texte qui la contient. On n’envoie pas la graphie « pour voir » en espérant que le moteur se corrige.
3. La correction, quand elle existe, préphonémise l’énoncé entier dans l’alphabet du tokenizer installé, substitue chaque marque approuvée dans cette chaîne, et passe la chaîne complète avec `is_phonemes=True`. Une substitution collée dans du texte brut serait rephonémisée.
4. Un second WAV, plus tard, fait réécouter l’énoncé entier substitué. La marque ne passe à `approved` qu’après cette écoute. Ce second WAV ne remplace pas la qualification de timbre du premier passage.
5. Au plus deux écarts `acceptable` sur un texte. Le troisième impose une réécriture du texte signé.

Deux codes, jamais fusionnés :

| Code | Quand | Ce qu’on ne fait pas |
|---|---|---|
| `phoneme_adapter_unqualified` | Un texte a besoin d’une entrée de lexique, et le chemin `is_phonemes=True` n’a pas été prouvé sur le wheel épinglé du LOT 0B | On ne retombe pas sur l’orthographe. On refuse le rendu |
| `phoneme_adapter_missing` | Le chemin est qualifié, mais ce moteur ne peut pas appliquer une entrée obligatoire. Piper est inclus : ignorer `--voice` ne réalise pas une entrée Kokoro | On ne marque pas l’entrée comme appliquée. On refuse ce moteur pour ce texte |

`phoneme_adapter_unqualified` dit que le mécanisme n’est pas encore prouvé. `phoneme_adapter_missing` dit que le mécanisme est exigé et que ce moteur ne l’applique pas. Une fixture qui émet l’un à la place de l’autre échoue.

## Après la qualification : cycle, repli, pilote

Ces règles décrivent ce que la liste qualifiée autorise. Elles ne sont pas implémentées dans ce lot.

Ensemble `V` : les `voice_id` dont `candidate_status` est `qualified`, et dont la clé existe dans le bin. Ordre fixe : `af_heart`, `af_bella`, `af_sarah`, `am_michael`, `am_adam`, restreint à `V`.

- Le premier Short du journal demande la première voix de cet ordre qui est dans `V`.
- Le Short suivant demande la voix suivante après la voix **effective** du dernier Short accepté.
- Une vidéo : un seul `voice_id` pour l’accroche, les beats, le CTA et la divulgation parlée.
- Échec de synthèse, silence ou WAV vide : on jette les WAV de cette vidéo et on reprend l’énoncé entier. Un seul saut, vers la Kokoro suivante du cycle qui est dans `V` et distincte de la dernière voix effective acceptée. Si ce saut échoue, reprise entière sur Piper `en_US-libritts-high`, locuteur effectif à documenter au moment du rendu.
- Un Short accepté en Piper ne compte pas comme un cran Kokoro. Le suivant reprend après la dernière Kokoro acceptée, et ne répète pas cette Kokoro.
- Moins de trois voix dans `V` : le pilote multivoix ne démarre pas. Piper ne compte pas dans les trois.
- L’écoute du WAV ne pose pas `validated_by_ear`. Ce champ n’apparaît que sur le MP4 final, avec le nom de l’auditeur, la date, et l’empreinte de ce MP4. Une QA verte, un hash de WAV, ou une fixture n’y suffisent pas. Un réencodage invalide l’approbation.

Divulgation, rappel pour le jour où un MP4 existera : lisible dès la première image, dite au plus tard à 3 s, rappel visuel pendant le CTA, durée 20 à 24 s. Le carton final seul ne satisfait pas ce placement. Ce plan ne dit pas que le code actuel le fait. `compose.py` dessine `disclosure.txt` sur le carton final (lignes 123 à 126). `voice.py` ne synthétise pas aujourd’hui une phrase de divulgation séparée en tête.

## Cas d’essai

À écrire plus tard contre le code. Non exécutés ici. Chaque cas a un résultat attendu binaire.

| Id | Situation | Attendu |
|---|---|---|
| E1 | Fixture qui écrit `validated_by_ear` avec nom, date et hash concordant, sans acte humain | Refus. Le champ reste absent |
| E2 | Scores tous ≥ 4, sans phrase signée du propriétaire | `candidate_status` reste `pending_human` |
| E3 | WAV de `af_bella` qualifié, puis demande d’approuver la vidéo | Refus. Le WAV ne pose pas `validated_by_ear` |
| E4 | MP4 écouté et signé, puis réencodage | L’approbation précédente ne couvre plus le nouveau hash |
| E5 | `qa.ok` vrai, écoute absente | La vidéo n’est pas approuvée |
| E6 | Deux voix nommées dans un même brief | Refus `voice_mismatch` avant synthèse |
| E7 | Échec au second segment | Aucun mélange Kokoro et Piper. Reprise de l’énoncé entier |
| E8 | Saut Kokoro réussi | Piper n’est pas synthétisé pour cette vidéo |
| E9 | Dernier Short accepté en Piper, dernière Kokoro acceptée `af_bella` | Le suivant demande la voix de `V` qui suit `af_bella` |
| E10 | Journal rejoué deux fois | Les mêmes `voice_id` |
| E11 | Moins de trois voix dans `V` | Le pilote multivoix ne démarre pas |
| E12 | Trois Kokoro distinctes qualifiées | Le pilote peut être proposé. Chaque MP4 attend encore sa propre écoute |
| E13 | Texte avec lexique, `is_phonemes` non prouvé sur le wheel | `phoneme_adapter_unqualified`. Pas de repli orthographique |
| E14 | Entrée obligatoire, moteur incapable de l’appliquer, y compris Piper | `phoneme_adapter_missing`, code différent de E13 |
| E15 | Marque absente du lexique | Phonémisée avec le reste, sans substitution, graphie intacte dans l’ASS |
| E16 | Trois marques `refused` | Réécriture du texte. Pas de quatrième dérogation |
| E17 | Durée assemblée 19,44 s | Refus. La porte 20 à 24 s ne bouge pas |
| E18 | `am_adam` F+ sans écoute | Absente de `V` |
| E19 | `am_adam` signée `qualified` par le propriétaire | Entre dans `V`, à sa place dans l’ordre fixe |
| E20 | Note `VOICES.md` ou temps de synthèse écrit comme qualification | Refus. Ces données ne sont pas une écoute |

## Synthèse

1. Cinq candidates, notes publiques A, A-, C+, C+ et F+, source `VOICES.md`. F+ n’élimine pas `am_adam`. L’oreille du propriétaire le fait, à l’aveugle, après quinze WAV du LOT 0B.
2. Les textes A, B et C sont fixés : nom court, phrase d’associé isolée, narration de 55 mots avec les neuf marques, la divulgation, des chiffres et des unités.
3. Les seuils 4/5 proposent une voix. Ils ne la qualifient pas. La qualification est une phrase signée, sur l’empreinte du WAV, et elle n’écrit pas `validated_by_ear`.
4. Une marque fausse bloque le texte. La préphonémisation de l’énoncé entier attend un adaptateur prouvé. `phoneme_adapter_unqualified` et `phoneme_adapter_missing` refusent deux situations différentes.
5. Trois Kokoro distinctes qualifiées sont la porte du pilote. Piper n’y compte pas. Moins de trois voix dans `V` : le pilote ne démarre pas, et aucune vidéo n’est déclarée validée.
