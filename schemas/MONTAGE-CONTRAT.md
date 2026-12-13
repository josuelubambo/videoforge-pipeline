# Contrat d'interface — médias réels et montage multi-plans (VIDEOFORGE 2026, correction P0 du 18/11/2026)

Ce contrat est commun à Grok et à Codex, et les noms de champs ci-dessous sont exacts. Un agent peut ajouter des champs, mais il ne doit ni en renommer ni en retirer. L'absence de preuve entraîne un refus : on ne déduit jamais une licence et on n'en invente jamais. Les 95 images du site, soit les 285 empreintes de `docs/vf2026/REGISTRE-REFUS-IMAGES.json`, restent exclues. Aucune image ni vidéo ne doit venir d'Amazon (amazon.com, m.media-amazon.com, images-amazon) ni de media-demo.org.

## A. Fiche de droits d'un média entrant

Chaque média téléchargé reçoit un dossier neuf, `essais/medias/entrant/<fournisseur>-<identifiant>/`. Ce dossier contient le fichier et `rights.json`, encodé en UTF-8 :

```
{
  "file": "<nom du fichier voisin>",
  "sha256": "<64 hexadécimaux minuscules du fichier>",
  "kind": "photo" | "clip",
  "depicts": "exact_product" | "ambiance",
  "asin": "<ASIN>" | null,
  "description": "<ce que montre le média, phrase courte en anglais>",
  "tags": ["grill", "steak"],
  "source": {"provider": "pexels|pixabay|mixkit|coverr|wikimedia|openverse|manufacturer|owner", "page_url": "https://…", "file_url": "https://…", "author": "…" | null, "retrieved_on": "AAAA-MM-JJ"},
  "license": {"name": "…", "url": "https://…", "quote": "<extrait exact de la licence autorisant l'usage commercial et la modification>", "commercial_use": true, "modification": true, "attribution_required": false, "attribution_text": null, "restrictions": ["…"]},
  "authorization": null | {"type": "written_permission" | "manufacturer_license" | "owner_shot", "by": "…", "date": "AAAA-MM-JJ", "evidence_path": "<chemin local de la preuve>", "evidence_sha256": "<SHA-256>", "recorded_by": "<personne>", "reviewed_by_human": true, "scope": ["commercial_video"], "platforms": ["shorts", "tiktok", "reels"], "expires_on": "AAAA-MM-JJ"},
  "scope": {"commercial_video": true, "platforms": ["shorts", "tiktok", "reels"]},
  "content_checks": {"identifiable_faces": false, "visible_brands": false, "device_resembling_product": false, "ai_generated": false},
  "verification": {"by": "grok", "status": "admissible" | "refused" | "uncertain", "reason": "…"}
}
```

Le rendu storyboard exige une plateforme explicite parmi `shorts`, `tiktok` et `reels`. Les listes `authorization.platforms` et `scope.platforms` doivent toutes deux couvrir cette plateforme pour un média produit prêt. L’échéance, si elle est renseignée, est inclusive.

La preuve est un fichier régulier sans lien dans le dossier du média, avec extension `.eml`, `.pdf`, `.txt`, `.md`, `.png` ou `.jpg`. Son SHA-256 déclaré doit correspondre au fichier et être distinct de chaque média du registre. Le propriétaire consigne l’identité de la personne ayant enregistré la preuve et la validation humaine de sa provenance.

## B. Règles d'admission

Le code applique ces règles et ne les contourne jamais. Chaque refus porte un code explicite.

- Un média est admis seulement si toutes les conditions suivantes sont réunies :
  - `verification.status` vaut `admissible` ;
  - le SHA-256 recalculé est égal à `sha256` ;
  - `license.quote` n'est pas vide ;
  - les URL de source et de licence sont en https ;
  - `commercial_use`, `modification` et `scope.commercial_video` valent vrai ;
  - l'empreinte est absente du registre des refus ;
  - aucun visage identifiable, aucune marque visible, aucun contenu généré par IA.
- `exact_product` exige en plus deux conditions : `asin` égal à l'ASIN du storyboard, et `authorization` non nulle avec un `evidence_path` lisible. Sinon le refus porte le code `exact_product_unauthorized`.
- Une `ambiance` dont `device_resembling_product` est vrai est refusée.
- Une ambiance n'est jamais présentée comme le produit. Elle porte toujours un badge visible, « Ambiance » ou « Illustration ».
- La qualité technique minimale est la suivante :
  - photo d'au moins 1920 px sur le grand côté ;
  - clip d'au moins 720 px sur le petit côté, d'au moins 2,0 s et d'au moins 23 i/s.
  Sinon le refus porte le code `resolution_too_low` ou `clip_too_short`.
- Les quasi-doublons visuels (dHash 64 bits, distance de Hamming ≤ 6) sont signalés. Un seul exemplaire est conservé par plan.

## C. Plan (shot) d'un storyboard v2

Champ `scenes[i].shots`, liste ordonnée. Une scène narrative peut contenir plusieurs plans. Le texte approuvé, les `claims` et la narration ne changent pas.

```
{
  "shot_id": "<scene_id>-a",
  "media_sha256": "<64 hex>" | null,
  "kind": "photo" | "clip" | "graphic",
  "depicts": "exact_product" | "ambiance" | "graphic",
  "asin": "<ASIN>" | null,
  "source_in": 0.0 | null,
  "source_out": 3.5 | null,
  "weight": 0.5,
  "motion": "none" | "push_in" | "pull_out" | "pan_left" | "pan_right" | "pan_up" | "pan_down",
  "focus": {"x": 0.5, "y": 0.45, "w": 0.6, "h": 0.5},
  "transition": {"type": "cut" | "fade" | "fadeblack" | "slideleft" | "slideup" | "smoothleft" | "circleopen", "duration": 0.25},
  "audio_segment": "<segment_id de la narration>",
  "cue": "<mot de la narration sur lequel couper>" | null,
  "badge": "Ambiance" | "Illustration" | null
}
```

- `media_sha256` ne peut être nul que pour `kind` égal à `graphic`.
- `source_in` et `source_out` s'appliquent aux clips seulement.
- Chaque `weight` est fini et strictement positif. La somme par scène vaut 1 à 10⁻⁶ près. Le calcul de couverture et le découpage normalisent les poids par cette somme.
- `focus` est la zone utile, normalisée de 0 à 1. `x` et `y` en donnent le centre, `w` sa largeur et `h` sa hauteur. Le recadrage doit la garder visible et le texte ne doit pas la masquer.
- `transition` décrit l'entrée dans le plan. Sa durée va de 0 à 0,5 s.

La voix du storyboard v2 garde les champs existants, avec en plus `"selection": {"source": "owner_preference", "sample": "C01", "sample_sha256": "…"}`. Le rendu applique exactement le moteur, `voice_id` et les paramètres de l'échantillon C01. La nouvelle narration reste `pending_human`.

## D. Manifeste de rendu : clé `montage`

```
"montage": {
  "shots": [{"shot_id", "scene_id", "media_sha256", "kind", "depicts", "asin", "start", "end", "duration", "source_in", "source_out", "motion", "transition", "focus", "audio_segment",
             "cut_snap": {"target": s, "word_gap": s | null, "offset": s},
             "rights": {"status": "admissible" | "refused", "code": "…" | null, "provider": "…", "license": "…", "rights_path": "…"},
             "badge": "…" | null}],
  "counts": {"shots": n, "clips": n, "photos": n, "graphics": n, "distinct_media": n},
  "qa": {
    "motion": [{"shot_id": "…", "mean_frame_diff": x, "static": bool}],
    "repetition": {"max_uses_same_media": n, "max_share_same_media": x},
    "dressing_only_share": x,
    "exact_product_share": x, "exact_product_shots": n, "exact_product_clips": n,
    "text_over_focus": [{"shot_id": "…", "overlap_ratio": x}],
    "cuts": [{"time": s, "offset_to_word_gap": s, "mid_word": bool}],
    "truncation": {"title": bool, "cta": bool},
    "unauthorized_media": ["<sha256>"]
  },
  "attributions": ["<attribution_text des médias à l’image>"],
  "contact_sheet": {"path": "…", "sha256": "…", "frames": [{"shot_id": "…", "time": s}]},
  "commercial": {"status": "PASS" | "REJECT" | "BLOCKED", "code": "…", "reasons": ["…"]}
}
```

`dressing_only_share` est la part de la durée sans média réel à l'image, c'est-à-dire un plan `graphic` seul ou un fond généré.

## E. Statut commercial

Avant la synthèse et l’encodage, un storyboard commercial doit obtenir `PRODUCT_MEDIA_READY`. Le manifeste enregistre le résultat sous `product_media_ready`. Un storyboard peut déclarer `"purpose": "technical_demo"` pour un rendu privé de démonstration avec statut commercial `BLOCKED`. Le contrat de provenance continue de s’appliquer.

- **BLOCKED**, code `COMMERCIAL_MEDIA_BLOCKED` : la bibliothèque ne contient aucun média `exact_product` admissible pour l'ASIN. La vidéo est alors une démonstration technique et jamais une publicité finalisée.
- **REJECT** : des médias produits admissibles existent mais le montage échoue à au moins un seuil. Un média non autorisé à l'image entraîne toujours REJECT.
- **PASS** : tous les seuils sont respectés.

`publishable` reste faux dans tous les cas tant que le propriétaire n'a pas écouté et approuvé.

Seuils par défaut, que Grok fixe et justifie :

| Seuil | Valeur |
|---|---|
| `exact_product_share` | ≥ 0,40 |
| `exact_product_shots` | ≥ 3 |
| `dressing_only_share` | ≤ 0,15 |
| `max_uses_same_media` | ≤ 2 |
| `max_share_same_media` | ≤ 0,25 |
| Plan statique | aucun au-delà de 1,2 s |
| Masquage du focus | `overlap_ratio` ≤ 0,10 |
| Coupes | aucune en milieu de mot, écart au silence ≤ 0,25 s |
| Troncature | aucune |
| Nombre de plans pour 20 à 24 s | de 6 à 14, chacun d'au moins 0,8 s |

## F. Sélection de voix du propriétaire

Le fichier `essais/voix/selection-proprietaire.json` a les droits 0600 :

```
{"sample": "C01", "sample_path": "essais/ecoute/C01.wav", "sample_sha256": "…", "engine": "…", "voice_id": "…", "params": {…}, "model": "…", "model_version": "…",
 "seal_path": "essais/scelle/ecoute.json", "seal_sha256": "…", "status": "owner_preference", "expressed_on": "2026-11-18", "validated_by_ear": false,
 "note": "Préférence exprimée par le propriétaire sur l'échantillon C01. Elle ne vaut pas validation à l'oreille d'un autre fichier."}
```

Seule l'entrée C01 du scellé est lue. Les autres entrées ne sont ni lues ni affichées.

Cette sélection fixe la voix du prochain pilote seulement. La rotation multivoix des productions suivantes reste intacte.

## Schéma JSON Draft 2020-12 · A · Fiche de droits

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": [
    "file",
    "sha256",
    "kind",
    "depicts",
    "asin",
    "description",
    "tags",
    "source",
    "license",
    "authorization",
    "scope",
    "content_checks",
    "verification"
  ],
  "properties": {
    "file": {
      "type": "string",
      "pattern": "^[^/\\\\]+$"
    },
    "sha256": {
      "type": "string",
      "pattern": "^[a-f0-9]{64}$"
    },
    "kind": {
      "enum": [
        "photo",
        "clip"
      ]
    },
    "depicts": {
      "enum": [
        "exact_product",
        "ambiance"
      ]
    },
    "asin": {
      "anyOf": [
        {
          "type": "string",
          "pattern": "^[A-Z0-9]{10}$"
        },
        {
          "type": "null"
        }
      ]
    },
    "description": {
      "type": "string",
      "minLength": 1
    },
    "tags": {
      "type": "array",
      "items": {
        "type": "string"
      }
    },
    "source": {
      "type": "object",
      "required": [
        "provider",
        "page_url",
        "file_url",
        "author",
        "retrieved_on"
      ],
      "properties": {
        "provider": {
          "enum": [
            "pexels",
            "pixabay",
            "mixkit",
            "coverr",
            "wikimedia",
            "openverse",
            "manufacturer",
            "owner"
          ]
        },
        "page_url": {
          "type": "string",
          "format": "uri",
          "pattern": "^https://[^/]+"
        },
        "file_url": {
          "type": "string",
          "format": "uri",
          "pattern": "^https://[^/]+"
        },
        "author": {
          "anyOf": [
            {
              "type": "string"
            },
            {
              "type": "null"
            }
          ]
        },
        "retrieved_on": {
          "type": "string",
          "format": "date",
          "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
        }
      }
    },
    "license": {
      "type": "object",
      "required": [
        "name",
        "url",
        "quote",
        "commercial_use",
        "modification",
        "attribution_required",
        "attribution_text",
        "restrictions"
      ],
      "properties": {
        "name": {
          "type": "string",
          "minLength": 1
        },
        "url": {
          "type": "string",
          "format": "uri",
          "pattern": "^https://[^/]+"
        },
        "quote": {
          "type": "string",
          "pattern": "\\S"
        },
        "commercial_use": {
          "const": true
        },
        "modification": {
          "const": true
        },
        "attribution_required": {
          "type": "boolean"
        },
        "attribution_text": {
          "anyOf": [
            {
              "type": "string"
            },
            {
              "type": "null"
            }
          ]
        },
        "restrictions": {
          "type": "array",
          "items": {
            "type": "string"
          }
        }
      }
    },
    "authorization": {
      "anyOf": [
        {
          "type": "object",
          "required": [
            "type",
            "by",
            "date",
            "evidence_path",
            "evidence_sha256",
            "recorded_by",
            "reviewed_by_human",
            "scope"
          ],
          "properties": {
            "type": {
              "enum": [
                "written_permission",
                "manufacturer_license",
                "owner_shot"
              ]
            },
            "by": {
              "type": "string",
              "minLength": 1
            },
            "date": {
              "type": "string",
              "format": "date",
              "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
            },
            "evidence_path": {
              "type": "string",
              "minLength": 1
            },
            "evidence_sha256": {
              "type": "string",
              "pattern": "^[0-9a-f]{64}$"
            },
            "recorded_by": {
              "type": "string",
              "minLength": 1
            },
            "reviewed_by_human": {
              "type": "boolean"
            },
            "platforms": {
              "type": "array",
              "items": {"enum": ["shorts", "tiktok", "reels"]}
            },
            "expires_on": {
              "type": "string",
              "format": "date",
              "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
            },
            "scope": {
              "type": "array",
              "items": {
                "type": "string",
                "minLength": 1
              },
              "contains": {
                "const": "commercial_video"
              }
            }
          }
        },
        {
          "type": "null"
        }
      ]
    },
    "scope": {
      "type": "object",
      "required": [
        "commercial_video",
        "platforms"
      ],
      "properties": {
        "commercial_video": {
          "const": true
        },
        "platforms": {
          "type": "array",
          "items": {
            "enum": [
              "shorts",
              "tiktok",
              "reels"
            ]
          },
          "minItems": 1
        }
      }
    },
    "content_checks": {
      "type": "object",
      "required": [
        "identifiable_faces",
        "visible_brands",
        "device_resembling_product",
        "ai_generated"
      ],
      "properties": {
        "identifiable_faces": {
          "const": false
        },
        "visible_brands": {
          "const": false
        },
        "device_resembling_product": {
          "type": "boolean"
        },
        "ai_generated": {
          "const": false
        }
      }
    },
    "verification": {
      "type": "object",
      "required": [
        "by",
        "status",
        "reason"
      ],
      "properties": {
        "by": {
          "const": "grok"
        },
        "status": {
          "enum": [
            "admissible",
            "refused",
            "uncertain"
          ]
        },
        "reason": {
          "type": "string",
          "minLength": 1
        }
      }
    }
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "depicts": {
            "const": "exact_product"
          }
        }
      },
      "then": {
        "properties": {
          "asin": {
            "type": "string",
            "pattern": "^[A-Z0-9]{10}$"
          },
          "authorization": {
            "type": "object",
            "required": [
              "type",
              "by",
              "date",
              "evidence_path",
              "scope"
            ],
            "properties": {
              "type": {
                "enum": [
                  "written_permission",
                  "manufacturer_license",
                  "owner_shot"
                ]
              },
              "by": {
                "type": "string",
                "minLength": 1
              },
              "date": {
                "type": "string",
                "format": "date",
                "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
              },
              "evidence_path": {
                "type": "string",
                "minLength": 1
              },
              "platforms": {
                "type": "array",
                "items": {"enum": ["shorts", "tiktok", "reels"]}
              },
              "expires_on": {
                "type": "string",
                "format": "date",
                "pattern": "^\\d{4}-\\d{2}-\\d{2}$"
              },
              "scope": {
                "type": "array",
                "items": {
                  "type": "string",
                  "minLength": 1
                },
                "contains": {
                  "const": "commercial_video"
                }
              }
            }
          }
        }
      },
      "else": {
        "properties": {
          "content_checks": {
            "properties": {
              "device_resembling_product": {
                "const": false
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "license": {
            "properties": {
              "attribution_required": {
                "const": true
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "license": {
            "properties": {
              "attribution_text": {
                "type": "string",
                "minLength": 1
              }
            }
          }
        }
      }
    }
  ]
}
```

## Schéma JSON Draft 2020-12 · C · Plan

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": [
    "shot_id",
    "media_sha256",
    "kind",
    "depicts",
    "asin",
    "source_in",
    "source_out",
    "weight",
    "motion",
    "focus",
    "transition",
    "audio_segment",
    "cue",
    "badge"
  ],
  "properties": {
    "shot_id": {
      "type": "string",
      "minLength": 1
    },
    "media_sha256": {
      "anyOf": [
        {
          "type": "string",
          "pattern": "^[a-f0-9]{64}$"
        },
        {
          "type": "null"
        }
      ]
    },
    "kind": {
      "enum": [
        "photo",
        "clip",
        "graphic"
      ]
    },
    "depicts": {
      "enum": [
        "exact_product",
        "ambiance",
        "graphic"
      ]
    },
    "asin": {
      "anyOf": [
        {
          "type": "string",
          "pattern": "^[A-Z0-9]{10}$"
        },
        {
          "type": "null"
        }
      ]
    },
    "source_in": {
      "anyOf": [
        {
          "type": "number",
          "minimum": 0
        },
        {
          "type": "null"
        }
      ]
    },
    "source_out": {
      "anyOf": [
        {
          "type": "number",
          "minimum": 0
        },
        {
          "type": "null"
        }
      ]
    },
    "weight": {
      "type": "number",
      "exclusiveMinimum": 0,
      "maximum": 1.000001
    },
    "motion": {
      "enum": [
        "none",
        "push_in",
        "pull_out",
        "pan_left",
        "pan_right",
        "pan_up",
        "pan_down"
      ]
    },
    "focus": {
      "type": "object",
      "required": [
        "x",
        "y",
        "w",
        "h"
      ],
      "properties": {
        "x": {
          "description": "Abscisse normalisée du centre de la zone utile",
          "type": "number",
          "minimum": 0,
          "maximum": 1
        },
        "y": {
          "description": "Ordonnée normalisée du centre de la zone utile",
          "type": "number",
          "minimum": 0,
          "maximum": 1
        },
        "w": {
          "type": "number",
          "minimum": 0,
          "maximum": 1
        },
        "h": {
          "type": "number",
          "minimum": 0,
          "maximum": 1
        }
      }
    },
    "transition": {
      "type": "object",
      "required": [
        "type",
        "duration"
      ],
      "properties": {
        "type": {
          "enum": [
            "cut",
            "fade",
            "fadeblack",
            "slideleft",
            "slideup",
            "smoothleft",
            "circleopen"
          ]
        },
        "duration": {
          "type": "number",
          "minimum": 0,
          "maximum": 0.5
        }
      }
    },
    "audio_segment": {
      "type": "string",
      "minLength": 1
    },
    "cue": {
      "anyOf": [
        {
          "type": "string",
          "minLength": 1
        },
        {
          "type": "null"
        }
      ]
    },
    "badge": {
      "enum": [
        "Ambiance",
        "Illustration",
        null
      ]
    }
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "kind": {
            "const": "graphic"
          }
        }
      },
      "then": {
        "properties": {
          "media_sha256": {
            "type": "null"
          },
          "depicts": {
            "const": "graphic"
          }
        }
      },
      "else": {
        "properties": {
          "media_sha256": {
            "type": "string",
            "pattern": "^[a-f0-9]{64}$"
          },
          "depicts": {
            "enum": [
              "exact_product",
              "ambiance"
            ]
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "kind": {
            "const": "clip"
          }
        }
      },
      "else": {
        "properties": {
          "source_in": {
            "type": "null"
          },
          "source_out": {
            "type": "null"
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "depicts": {
            "const": "exact_product"
          }
        }
      },
      "then": {
        "properties": {
          "asin": {
            "type": "string",
            "pattern": "^[A-Z0-9]{10}$"
          }
        }
      }
    }
  ]
}
```

### Narration C01 et essais privés

C01 est synthétisée à vitesse 1,0. Le montage utilise le même tempo pour toute
la piste, de 1,0 à 1,08, et indique sa raison dans `audio.tempo_reason`.
L’assemblage mesure les échantillons produits par FFmpeg avant de calculer les
remplissages. Si la narration déborde, le storyboard doit donner de la place
à la voix ou le script doit être raccourci.

Le profil de `tools/vf_narration.py` règle les pauses d’écoute sans changer les
mots approuvés. Le WAV et son manifeste portent `purpose: voice_trial` et
`publishable: false`. Le cache et l’outbox refusent ce format. Seul cet essai
peut appliquer une substitution `pending_human`. En commercial, une entrée
sans approbation humaine donne `brand_pronunciation_unqualified`.

Pour le plan du montage C01, les horodatages ASR contigus peuvent être
affinés à partir du PCM normalisé. L’intervalle mesuré sous −52 dBFS doit
ménager une image complète avec 5 ms de garde de chaque côté. La correction
reste voisine du repère ASR et conserve les deux mots. Le manifeste enregistre
les intervalles retenus pour les contrôles de coupe existants.
