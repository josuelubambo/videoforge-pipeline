# Contrat natif Storyboard VIDEOFORGE v1

VideoForge · RESEARCH_ONLY · **PROPOSED**. Le schéma décrit un brouillon et son état de validation. Les contrôles sémantiques déterminent l’admissibilité commerciale. Les temps sont exprimés en secondes de lecture et les coordonnées sont normalisées depuis le coin supérieur gauche.

## JSON Schema Draft 2020-12

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Storyboard VIDEOFORGE v1",
  "type": "object",
  "additionalProperties": false,
  "required": ["version", "video_id", "product", "voice", "disclosure", "scenes"],
  "properties": {
    "version": {"const": 1},
    "purpose": {"enum": ["commercial", "technical_demo"]},
    "video_id": {"$ref": "#/$defs/id"},
    "product": {"$ref": "#/$defs/product"},
    "voice": {"$ref": "#/$defs/voice"},
    "disclosure": {"$ref": "#/$defs/disclosure"},
    "scenes": {
      "type": "array",
      "minItems": 5,
      "maxItems": 12,
      "items": {"$ref": "#/$defs/scene"},
      "allOf": [
        {"contains": {"properties": {"role": {"const": "hook"}}}, "minContains": 1, "maxContains": 1},
        {"contains": {"properties": {"role": {"const": "product"}}}, "minContains": 1, "maxContains": 1},
        {"contains": {"properties": {"role": {"const": "feature"}}}, "minContains": 2, "maxContains": 3},
        {"contains": {"properties": {"role": {"const": "tradeoff"}}}, "minContains": 1, "maxContains": 1},
        {"contains": {"properties": {"role": {"const": "cta"}}}, "minContains": 1, "maxContains": 1}
      ]
    }
  },
  "$defs": {
    "id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$"},
    "text": {"type": "string", "pattern": "\\S"},
    "nullableText": {"anyOf": [{"$ref": "#/$defs/text"}, {"type": "null"}]},
    "url": {"type": "string", "format": "uri", "pattern": "^https://[^\\s]+$"},
    "hash": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    "path": {"type": "string", "pattern": "^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$"},
    "ratio": {"type": "number", "minimum": 0, "maximum": 1},
    "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 24},
    "product": {
      "type": "object",
      "additionalProperties": false,
      "required": ["asin", "product_id", "guide_url", "utm"],
      "properties": {
        "asin": {"type": "string", "pattern": "^[A-Z0-9]{10}$"},
        "product_id": {"anyOf": [{"$ref": "#/$defs/id"}, {"type": "null"}]},
        "guide_url": {"$ref": "#/$defs/url"},
        "utm": {
          "type": "object",
          "additionalProperties": false,
          "required": ["utm_source", "utm_medium", "utm_campaign", "utm_content"],
          "properties": {
            "utm_source": {"$ref": "#/$defs/id"},
            "utm_medium": {"$ref": "#/$defs/id"},
            "utm_campaign": {"$ref": "#/$defs/id"},
            "utm_content": {"$ref": "#/$defs/id"}
          }
        }
      }
    },
    "listeningValidation": {
      "type": "object",
      "additionalProperties": false,
      "required": ["status", "by", "date", "render_sha256", "evidence_ref"],
      "properties": {
        "status": {"enum": ["pending_human", "validated_by_ear", "rejected_by_ear"]},
        "by": {"$ref": "#/$defs/nullableText"},
        "date": {"type": ["string", "null"], "format": "date-time"},
        "render_sha256": {"anyOf": [{"$ref": "#/$defs/hash"}, {"type": "null"}]},
        "evidence_ref": {"$ref": "#/$defs/nullableText"}
      },
      "if": {"properties": {"status": {"const": "pending_human"}}},
      "then": {
        "properties": {
          "by": {"type": "null"},
          "date": {"type": "null"},
          "render_sha256": {"type": "null"},
          "evidence_ref": {"type": "null"}
        }
      },
      "else": {
        "properties": {
          "by": {"$ref": "#/$defs/text"},
          "date": {"type": "string", "format": "date-time"},
          "render_sha256": {"$ref": "#/$defs/hash"},
          "evidence_ref": {"$ref": "#/$defs/text"}
        }
      }
    },
    "voice": {
      "type": "object",
      "additionalProperties": false,
      "required": ["voice_id", "engine", "model", "version", "selection_reason", "listening_validation"],
      "properties": {
        "voice_id": {"$ref": "#/$defs/id"},
        "engine": {"enum": ["kokoro", "piper"]},
        "model": {"$ref": "#/$defs/text"},
        "version": {"$ref": "#/$defs/text"},
        "selection_reason": {"$ref": "#/$defs/text"},
        "listening_validation": {"$ref": "#/$defs/listeningValidation"}
      }
    },
    "claim": {
      "type": "object",
      "additionalProperties": false,
      "required": ["text", "source_url", "source_quote"],
      "properties": {
        "text": {"$ref": "#/$defs/text"},
        "source_url": {"$ref": "#/$defs/url"},
        "source_quote": {"$ref": "#/$defs/text"}
      }
    },
    "provenance": {
      "type": "object",
      "additionalProperties": false,
      "required": ["source_type", "license", "authorized_by", "scope_video", "evidence"],
      "properties": {
        "source_type": {"enum": ["FICHE_AMAZON", "amazon_paapi", "FABRICANT_OFFICIEL", "owner", "pexels", "generated_local", "unknown"]},
        "license": {"$ref": "#/$defs/nullableText"},
        "authorized_by": {"$ref": "#/$defs/nullableText"},
        "scope_video": {"type": "boolean"},
        "evidence": {"$ref": "#/$defs/nullableText"}
      },
      "if": {"properties": {"scope_video": {"const": true}}},
      "then": {
        "properties": {
          "source_type": {"not": {"const": "unknown"}},
          "license": {"$ref": "#/$defs/text"},
          "authorized_by": {"$ref": "#/$defs/text"},
          "evidence": {"$ref": "#/$defs/text"}
        }
      }
    },
    "safeZone": {
      "type": "object",
      "additionalProperties": false,
      "required": ["x", "y", "width", "height"],
      "properties": {
        "x": {"$ref": "#/$defs/ratio"},
        "y": {"$ref": "#/$defs/ratio"},
        "width": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
        "height": {"type": "number", "exclusiveMinimum": 0, "maximum": 1}
      }
    },
    "crop": {
      "type": "object",
      "additionalProperties": false,
      "required": ["mode", "safe_zone"],
      "properties": {
        "mode": {"enum": ["contain", "cover"]},
        "safe_zone": {"$ref": "#/$defs/safeZone"}
      }
    },
    "motion": {
      "type": "object",
      "additionalProperties": false,
      "required": ["type", "params"],
      "properties": {"type": {"type": "string"}, "params": {"type": "object"}},
      "oneOf": [
        {"properties": {"type": {"const": "none"}, "params": {"type": "object", "maxProperties": 0}}},
        {
          "properties": {
            "type": {"const": "zoom"},
            "params": {
              "type": "object",
              "additionalProperties": false,
              "required": ["from_scale", "to_scale", "anchor_x", "anchor_y"],
              "properties": {
                "from_scale": {"type": "number", "minimum": 1, "maximum": 2},
                "to_scale": {"type": "number", "minimum": 1, "maximum": 2},
                "anchor_x": {"$ref": "#/$defs/ratio"},
                "anchor_y": {"$ref": "#/$defs/ratio"}
              }
            }
          }
        },
        {
          "properties": {
            "type": {"const": "pan"},
            "params": {
              "type": "object",
              "additionalProperties": false,
              "required": ["from_x", "to_x", "from_y", "to_y"],
              "properties": {
                "from_x": {"$ref": "#/$defs/ratio"},
                "to_x": {"$ref": "#/$defs/ratio"},
                "from_y": {"$ref": "#/$defs/ratio"},
                "to_y": {"$ref": "#/$defs/ratio"}
              }
            }
          }
        },
        {
          "properties": {
            "type": {"const": "clip"},
            "params": {
              "type": "object",
              "additionalProperties": false,
              "required": ["start_seconds"],
              "properties": {"start_seconds": {"type": "number", "minimum": 0}}
            }
          }
        }
      ]
    },
    "media": {
      "type": "object",
      "additionalProperties": false,
      "required": ["path", "sha256", "provenance", "kind", "depiction", "crop", "motion"],
      "properties": {
        "path": {"anyOf": [{"$ref": "#/$defs/path"}, {"type": "null"}]},
        "sha256": {"anyOf": [{"$ref": "#/$defs/hash"}, {"type": "null"}]},
        "provenance": {"$ref": "#/$defs/provenance"},
        "kind": {"enum": ["photo", "illustration", "clip"]},
        "depiction": {"enum": ["product", "ambience"]},
        "crop": {"$ref": "#/$defs/crop"},
        "motion": {"$ref": "#/$defs/motion"}
      },
      "allOf": [
        {
          "if": {"properties": {"provenance": {"properties": {"scope_video": {"const": true}}}}},
          "then": {"properties": {"path": {"$ref": "#/$defs/path"}, "sha256": {"$ref": "#/$defs/hash"}}}
        },
        {
          "if": {"properties": {"motion": {"properties": {"type": {"const": "clip"}}}}},
          "then": {"properties": {"kind": {"const": "clip"}}}
        }
      ]
    },
    "duration": {
      "type": "object",
      "additionalProperties": false,
      "required": ["min", "max", "target"],
      "properties": {
        "min": {"$ref": "#/$defs/seconds"},
        "max": {"$ref": "#/$defs/seconds"},
        "target": {"$ref": "#/$defs/seconds"}
      }
    },
    "narration": {
      "type": "object",
      "additionalProperties": false,
      "required": ["segment_id"],
      "properties": {"segment_id": {"$ref": "#/$defs/id"}}
    },
    "subtitles": {
      "type": "object",
      "additionalProperties": false,
      "required": ["style", "max_lines", "max_chars"],
      "properties": {
        "style": {"enum": ["highlighted_ass", "none"]},
        "max_lines": {"type": "integer", "minimum": 0, "maximum": 2},
        "max_chars": {"type": "integer", "minimum": 0, "maximum": 40}
      },
      "if": {"properties": {"style": {"const": "none"}}},
      "then": {"properties": {"max_lines": {"const": 0}, "max_chars": {"const": 0}}},
      "else": {"properties": {"max_lines": {"minimum": 1}, "max_chars": {"minimum": 1}}}
    },
    "disclosure": {
      "type": "object",
      "additionalProperties": false,
      "required": ["text", "narration", "overlay_start", "spoken_start_max", "repeat_on_cta"],
      "properties": {
        "text": {"const": "Disclosure: This demo contains partner links."},
        "narration": {"$ref": "#/$defs/narration"},
        "overlay_start": {"const": 0},
        "spoken_start_max": {"const": 3},
        "repeat_on_cta": {"const": true}
      }
    },
    "scene": {
      "type": "object",
      "additionalProperties": false,
      "required": ["scene_id", "role", "approved_text", "claims", "media", "duration", "narration", "subtitles"],
      "properties": {
        "scene_id": {"$ref": "#/$defs/id"},
        "role": {"enum": ["hook", "product", "feature", "tradeoff", "cta"]},
        "approved_text": {"$ref": "#/$defs/text"},
        "claims": {"type": "array", "items": {"$ref": "#/$defs/claim"}},
        "media": {"anyOf": [{"$ref": "#/$defs/media"}, {"type": "null"}]},
        "duration": {"$ref": "#/$defs/duration"},
        "narration": {"$ref": "#/$defs/narration"},
        "subtitles": {"$ref": "#/$defs/subtitles"}
      },
      "allOf": [
        {
          "if": {"properties": {"role": {"const": "cta"}}},
          "then": {
            "properties": {
              "media": {"type": "null"},
              "subtitles": {"properties": {"style": {"const": "none"}}},
              "approved_text": {"enum": ["Read the full guide. Link in bio.", "Read the guide. Link in bio.", "Full guide in bio.", "See the full review. Link in bio."]}
            }
          }
        },
        {
          "if": {"properties": {"role": {"enum": ["product", "feature", "tradeoff"]}}},
          "then": {"properties": {"claims": {"minItems": 1}}}
        }
      ]
    }
  }
}
```

## Exemple complet · Acme Precision B00DEMO001

**PROPOSED**. L’origine `.example`, les affirmations et leurs extraits sont des données de démonstration. Le nom et le chemin du guide viennent du contexte fourni. La correspondance exacte des extraits avec le guide est **UNKNOWN**.

```json
{
  "version": 1,
  "video_id": "tw-alpha-grillers-guide-01",
  "product": {
    "asin": "B00DEMO001",
    "product_id": null,
    "guide_url": "https://demo-site.example/acme-precision-timer-pro/",
    "utm": {
      "utm_source": "youtube",
      "utm_medium": "organic_video",
      "utm_campaign": "alpha-grillers-guide",
      "utm_content": "tw-alpha-grillers-guide-01"
    }
  },
  "voice": {
    "voice_id": "af_heart",
    "engine": "kokoro",
    "model": "kokoro-v1.0.onnx",
    "version": "0.6.1",
    "selection_reason": "Candidate à qualifier pour le guide anglophone.",
    "listening_validation": {
      "status": "pending_human",
      "by": null,
      "date": null,
      "render_sha256": null,
      "evidence_ref": null
    }
  },
  "disclosure": {
    "text": "Disclosure: This demo contains partner links.",
    "narration": {"segment_id": "n-disclosure"},
    "overlay_start": 0,
    "spoken_start_max": 3,
    "repeat_on_cta": true
  },
  "scenes": [
    {
      "scene_id": "hook-01",
      "role": "hook",
      "approved_text": "Checking the elapsed reading?",
      "claims": [],
      "media": null,
      "duration": {"min": 2, "max": 3, "target": 2.5},
      "narration": {"segment_id": "n-hook"},
      "subtitles": {"style": "highlighted_ass", "max_lines": 1, "max_chars": 16}
    },
    {
      "scene_id": "product-01",
      "role": "product",
      "approved_text": "Acme Precision Instant Read Precision Timer.",
      "claims": [
        {
          "text": "Acme Precision Instant Read Precision Timer",
          "source_url": "https://demo-site.example/acme-precision-timer-pro/",
          "source_quote": "Acme Precision Instant Read Precision Timer"
        }
      ],
      "media": null,
      "duration": {"min": 5.5, "max": 7, "target": 6.5},
      "narration": {"segment_id": "n-product"},
      "subtitles": {"style": "highlighted_ass", "max_lines": 1, "max_chars": 16}
    },
    {
      "scene_id": "feature-01",
      "role": "feature",
      "approved_text": "The guide describes a digital display.",
      "claims": [
        {
          "text": "Digital display",
          "source_url": "https://demo-site.example/acme-precision-timer-pro/",
          "source_quote": "Digital display"
        }
      ],
      "media": null,
      "duration": {"min": 2.5, "max": 4, "target": 3},
      "narration": {"segment_id": "n-feature-01"},
      "subtitles": {"style": "highlighted_ass", "max_lines": 1, "max_chars": 16}
    },
    {
      "scene_id": "feature-02",
      "role": "feature",
      "approved_text": "The guide describes a folding probe.",
      "claims": [
        {
          "text": "Folding probe",
          "source_url": "https://demo-site.example/acme-precision-timer-pro/",
          "source_quote": "Folding probe"
        }
      ],
      "media": null,
      "duration": {"min": 2.5, "max": 4, "target": 3},
      "narration": {"segment_id": "n-feature-02"},
      "subtitles": {"style": "highlighted_ass", "max_lines": 1, "max_chars": 16}
    },
    {
      "scene_id": "tradeoff-01",
      "role": "tradeoff",
      "approved_text": "The probe is for spot checks, not continuous monitoring.",
      "claims": [
        {
          "text": "Spot checks only",
          "source_url": "https://demo-site.example/acme-precision-timer-pro/",
          "source_quote": "For spot checks only"
        }
      ],
      "media": null,
      "duration": {"min": 3, "max": 4.5, "target": 3.5},
      "narration": {"segment_id": "n-tradeoff"},
      "subtitles": {"style": "highlighted_ass", "max_lines": 1, "max_chars": 16}
    },
    {
      "scene_id": "cta-01",
      "role": "cta",
      "approved_text": "Read the full guide. Link in bio.",
      "claims": [],
      "media": null,
      "duration": {"min": 3, "max": 4, "target": 3.5},
      "narration": {"segment_id": "n-cta"},
      "subtitles": {"style": "none", "max_lines": 0, "max_chars": 0}
    }
  ]
}
```

Les cibles totalisent 22 s. Le plan audio prévoit l’accroche puis la divulgation, avec début de cette dernière au plus tard à 3 s et fin avant la narration du nom. La divulgation peut traverser la coupe visuelle vers le carton du nom. Le carton réserve alors une plage à la fin de la phrase puis au nom, sans superposition de voix. Les fenêtres audio et la lisibilité restent **UNKNOWN** avant synthèse. Le brouillon est refusé commercialement pour son origine illustrative, l’identité interne non résolue, les preuves éditoriales non vérifiées et l’écoute en attente. Le carton `media: null` est admissible dès que l’identité et le nom exact sont prouvés.

## Validation sémantique commerciale

| Contrôle | Règle PROPOSED |
|---|---|
| Identité et destination | Exiger des `scene_id` et `segment_id` uniques, segment de divulgation compris. Résoudre `product_id` vers l’ASIN et la variante exacts. Vérifier l’origine VideoForge et le guide correspondant. `guide_url` est canonique, sans fragment ni `utm_*` embarqué. Activer les contrôles `format`. Construire l’URL avec les UTM une seule fois. Refuser les domaines d’exemple et les destinations Amazon ou `/go/` dans le CTA ou la légende. |
| Éditorial | L’accroche ouvre, puis viennent le nom complet, deux à trois faits distincts, un compromis réel et le CTA gelé. Signer texte et lexique avant synthèse. Vérifier les citations verbatim dans leur contexte, y compris chiffres, unités, négations et lien avec l’ASIN. Pour `tradeoff`, exiger une limite concrète et sourcée qui aide à choisir. Refuser les conseils génériques tenant lieu de limite, les essais inventés, prix, notes, témoignages et promesses non étayés. Le carton produit affiche le nom exact en entier, avec preuve éditoriale signée. |
| Refus d’incorporation | Avant rendu et sur tout hit de cache, refuser sans exception les médias issus des 95 entrées `IMAGE AFFICHÉE NON LICENCIÉE`. Contrôler le registre de référence et la filiation du fichier, y compris copies renommées ou transformées. Refuser toute illustration générique ou tout clip de stock présenté comme le produit, y compris `generated_local` ou Pexels, quel que soit le rôle déclaré et même avec `scope_video: true`. Vérifier aussi la représentation effective sur l’image, le texte et la légende. Refuser toute incrustation de fiche Amazon, `amazon_paapi` ou image API équivalente tant qu’une licence vidéo écrite applicable n’a pas été lue et vérifiée. La preuve historique sur un lien d’image de 24 h n’autorise aucune incrustation. `scope_video: true` ne lève aucun de ces refus. |
| Médias admissibles | Un média admis exige une empreinte concordante, un fichier régulier du type décodé attendu et une preuve consultable du titulaire ou de son mandataire. Vérifier licence, autorité, transformations, usage commercial, canaux, territoire et échéance. Pour une représentation produit, prouver le modèle et la variante exacts. Un plan d’ambiance documenté est recevable s’il est perçu comme ambiance et si son usage est couvert. Toute filiation ou admissibilité indéterminée suspend l’incorporation. |
| Divulgation | Incruster la phrase signée, lisible et complète sur l’image décodée à 0,0 s. Maintenir son affichage pendant la divulgation initiale, puis l’afficher à nouveau durant le CTA entier. Prononcer la phrase complète dans une narration dont le premier mot est audible à `t ≤ 3,0 s`, avant la narration produit et le CTA. Le rappel au CTA est visuel. Le calque ne crée aucun plan supplémentaire et la phrase parlée consomme une seule plage du budget audio, sans voix concurrente. |
| Temps et cadrage | Exiger `min ≤ target ≤ max`, une somme des cibles dans `[20,24]` s, puis des durées nettes résolues dans les bornes et une durée audio et MP4 décodé dans `[20,24]` s. Dériver les fenêtres du WAV, avec pauses explicites et poignées de transition hors durée nette. Refuser les débordements. Vérifier 30 i/s, l’emprise des glyphes, des contours et des ombres, puis les zones sûres aux transitions et aux extrêmes du mouvement. Vérifier `x + width ≤ 1`, `y + height ≤ 1`, les limites du clip, la racine autorisée, l’absence de liens et les composants `.` ou `..`. |
| Voix et écoute | Résoudre moteur, modèle, version et identité vocale avant synthèse. Une identité effective couvre tous les segments, divulgation comprise. Un changement de voix entraîne la reprise intégrale de la narration et de ses dérivés, avec repli centralisé selon `ARCHITECTURE-CIBLE.md`. Seule une écoute réelle par une personne habilitée peut renseigner un état terminal, sur preuve signée et vérifiée liant identité, date, voix effective et SHA-256 du MP4 livré. Une preuve WAV peut compléter celle du MP4. Toute modification du rendu invalide l’écoute précédente. Le moteur, les fixtures, les dérogations ASR et la QA ne produisent pas cette preuve. |
| Remise | Conserver texte signé, preuves de droits, manifeste, mesures et avis humain. L’admission exige QA réussie et signature sur le rendu, les droits et la légende du guide. L’outbox reste privée avec `published: false`. |

## Adoption et retour au brief existant

| Entrée actuelle | Correspondance et décision |
|---|---|
| `input.json` fourni | **VERIFIED** Il contient `input_sha256`, comme l’état écrit par `short.py:646–651,680–685`. Le brief source est lu via `brief_path` (`short.py:606–615`). Textes, décor, médias, identifiants et voix du pilote 1306 restent **UNKNOWN**. |
| `post_id`, `asin`, `product_name`, `source_text` | Conserver `post_id` comme identifiant WordPress. Renseigner `product_id` depuis la correspondance éditoriale approuvée. Préserver nom et source utilisés par les validations historiques. `short.py:354–369,779–790`. |
| `hook`, `beats[]`, `cta`, `disclosure` | Affecter les rôles selon la revue éditoriale. Le mode storyboard compile le calque et le segment audio de divulgation. Le mode historique garde son ordre et son mode de composition. `voice.py:196–210`, `compose.py:40–47,112–139`. |
| `hook.clip`, `beats[].image`, sidecars | Requalifier droits et identité à partir des fichiers et empreintes. `authorized` ne démontre pas le périmètre vidéo. Les cartons typographiques utilisent `media: null`. `provenance.py:54–110`, `compose.py:81–85,112–126`. |
| `segment.voice`, `segment.speed`, `listening_approvals` | Conserver le contrat historique en mode legacy. En storyboard, imposer une seule identité vocale effective et faire signer le MP4. Les écarts ASR restent attachés à leur propre preuve. `voice.py:196–210`, `subs.py:57–94`. |
| Cache et sortie | **PROPOSED** Entrée storyboard sous drapeau désactivé par défaut, empreinte versionnée et sortie distincte. Conserver brief, sidecars et artefacts historiques pour la recette de retour arrière. |


Pour revenir au moteur historique, utiliser `VIDEOFORGE_STORYBOARD_ENABLED=0` avec le brief historique, ses pièces et un nouveau dossier de sortie. Son exécution exige `--execute --technical-demo` et produit un manifeste `technical_demo`, `BLOCKED`, `published: false` et `publishable: false`. Sans `--technical-demo`, l’exécution historique renvoie `PRODUCT_MEDIA_NOT_READY` avant la synthèse. La simulation éditoriale reste disponible sans `--execute`.

### Débit de narration

Le débit FFmpeg est de 1,0 par défaut. Un seul tempo s’applique à tous les segments.
Une fenêtre trop courte peut justifier une accélération jusqu’à 1,08. Au-delà,
`narration_too_long` indique la durée nécessaire et la durée disponible avant
l’encodage vidéo. Le manifeste consigne le tempo, sa raison, les durées naturelles
et les textes approuvés et parlés. Moteur, voix, modèle et vitesse de synthèse
sont identiques pour tous les segments.

`tools/vf_narration.py` produit un WAV C01 et son manifeste privé. Son profil
peut définir des pauses par identifiant du segment précédent, entre 0,15 et
0,45 s. Les transitions sans valeur gardent 0,08 s. Le profil peut modifier
les virgules, points et deux-points de la forme parlée et rogner les silences
de bord au seuil de −50 dBFS avec une marge de 25 ms.
`tools/vf_voice_check.py` vérifie le signal et la transcription ASR locale.
Dans tout le WAV, une plage silencieuse compte au moins 4 ms de trames à
−60 dBFS ou moins. Le niveau d’une trame est la plus grande amplitude absolue
parmi les canaux. À chaque bord, la première trame hors silence est à
distance `d = 0`. Dans les 8 ms qui suivent cette trame en s’éloignant du
silence, le plafond d’amplitude monte linéairement de `Q` à `R`, où
`Q = 0,001 × R` est le seuil de silence et `R` le plein niveau PCM.
À la distance `d` en secondes, une trame à −45 dBFS ou plus déclenche
`speech_cut_at_boundary` si son amplitude dépasse strictement
`Q + (R − Q) × d / 0,008`. Les trames sous −45 dBFS ne déclenchent pas ce
défaut. La pente maximale impose un fondu de 8 ms à plein niveau. La même
règle s’applique à tout échantillon, que la transition présente des paliers,
une rampe ou du bruit. L’instant signalé est celui de la première trame de
silence à l’arrêt et de la première trame hors silence à la reprise.

Sur les WAV B et C à 48 kHz, la plus forte amplitude juste hors silence
vaut 55 en PCM16 (−55,5 dBFS), sous le niveau de parole de 184,27.
Dans les 8 ms, les pentes maximales des trames au niveau de parole sont de
1,445 et 1,447 million d’unités PCM16/s. La limite de 4,092 millions laisse
une marge de 2,645 millions d’unités/s sur la plus forte pente mesurée.
[Mesures PCM](../../essais/voix-c01/validation/fix4/enveloppe.log)

La durée de silence de 4 ms et les fenêtres de jonction de 5 ms sont
arrondies à la trame la plus proche, avec un minimum d’une trame.
Le minimum de silence est passé de 5 à 4 ms le 19/11 sur décision du
propriétaire : sur les 58 WAV de narration locaux distincts, 4 ms et 3 ms
détectent exactement les mêmes coupures que 5 ms, sans faux positif.
À la fin d’un segment, au début du suivant et au milieu de la pause, deux
fenêtres adjacentes actives à −45 dBFS ou plus déclenchent aussi le défaut.
Les franchissements de ces frontières par les horodatages ASR sont
consignés à titre diagnostique.

Le filtre `loudnorm=I=-14:TP=-2.0:LRA=11` réalise les deux passes
de normalisation. La seconde affine la sonie du PCM limité par la première.
