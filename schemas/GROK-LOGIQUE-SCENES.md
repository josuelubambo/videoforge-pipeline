# Logique des scènes — porte commerciale

La porte lit le manifeste `montage` et la bibliothèque. Elle n'écrit rien et ne publie pas. `publishable` reste faux : l'écoute du propriétaire ne se simule pas.

## Rôle visuel

Accroche : le problème, en une image réelle et courte, avant le nom du produit.
Produit : le héros du produit exact, nom entier, sujet dégagé.
Caractéristique : un détail, ou la démonstration filmée d'une seule preuve.
Compromis : la limite, sur le produit réel ou sur une ambiance badgée.
CTA : l'invitation au guide, titre entier, produit encore reconnaissable.

## Plans attendus

Quatre images, dans cet ordre : héros du produit exact, détail, démonstration filmée, ambiance. Le montage visé tient 8 à 12 plans dynamiques. La porte applique le contrat, section E : de 6 à 14 plans, chacun au moins 0,8 s, pour une vidéo de 20 à 24 s. Huit à douze plans restent l'intérieur de cette fenêtre.

## Si un média manque

Aucune forme géométrique ne remplace le produit. Le repli est une ambiance avec le badge « Ambiance » ou « Illustration », et le marqueur visible « Média produit requis ». Sans média `exact_product` admissible pour l'ASIN, le statut est BLOCKED, code `COMMERCIAL_MEDIA_BLOCKED` : démonstration technique, pas une publicité.

## Durée, mouvement, texte

Un plan mesuré statique ne dépasse pas 1,2 s. L'entrée du plan dure au plus 0,5 s : cut, fade, fadeblack, slideleft, slideup, smoothleft ou circleopen. La coupe tombe sur un silence entre les mots, jamais au milieu d'un mot, à 0,25 s au plus. Le texte reste hors du `focus` : le recouvrement ne dépasse pas 0,10.

## Seuils retenus

`exact_product_share` ≥ 0,40 : le produit réel occupe assez la durée.
`exact_product_shots` ≥ 3 : un seul gros plan ne suffit pas.
`dressing_only_share` ≤ 0,15 : cartons et formes restent minoritaires.
`max_uses_same_media` ≤ 2 : une photo ne revient pas sans cesse.
`max_share_same_media` ≤ 0,25 : un seul fichier ne porte pas la vidéo.
Plan statique ≤ 1,2 s : le mouvement doit se voir.
Recouvrement du focus ≤ 0,10 : le sujet n'est pas masqué.
Coupe : mot entier, écart au silence ≤ 0,25 s, sinon l'audio et l'image décrochent.
Troncature : titre et CTA entiers, sinon l'offre est illisible.
Plans : 6 à 14, aucun sous 0,8 s, sinon le montage clignote.

Un média non autorisé à l'image donne REJECT, code `unauthorized_media`, avant BLOCKED. Un champ absent donne `missing_<champ>` et interdit PASS. Une ambiance sans badge est refusée.
