# DuckHLI v2.0 (Human-Language Interface)

A statically typed, zero-dependency **prompt-replacement DSL** for real-time AI game development, derived empirically from A statically typed, zero-dependency **Human-Language Interface** (HLI, a nod to CLI) prompt-replacement DSL for real-time AI game development, derived empirically from **566 historical dev pins**, **82 structured inbox packets**, and **133 commits**.

Built by [QuackLabs](https://quacklabs.dev) | [Interactive HF Playground](https://huggingface.co/spaces/qu4cklabs/duck-hli-playground) | [Taxonomy Dataset](https://huggingface.co/datasets/qu4cklabs/realtime-gamedev-hli-taxonomy) | [Contact](mailto:contact@quacklabs.dev)

---

## Overview

When you build a 3D game with AI, you end up typing the same giant paragraphs over and over: "keep it grounded at Z=0, do not stray from the reference picture, check it does not clip the doorway, show me 3 options before locking it in."

**DuckHLI** turns those repeated paragraphs into compact, one-line typed commands (`verbs` + `|>` pipelines + `@MODIFIER` **DuckHLI** (Human-Language Interface) turns those repeated paragraphs into compact, one-line typed commands (`verbs` + `|>` pipelines + `@MODIFIER` guardrails). A tiny zero-dependency Python parser checks types and rules before an AI agent executes anything, then chains straight into preflight verification and human review.straight into preflight verification and human review.

## Technical Details

### Zero-Dependency Implementation
- `hli_parser.py`: Python 3.12 stdlib parser, typechecker, and skill dispatch planner with **14 built-in unit tests** (`python hli_parser.py --test`).
- `hli_language.json`: Formal schema defining all **10 verbs**, **8 precedence-ordered `@MODIFIER` decorators**, context bindings (`$TARGET`, `$CARRY`, `$REFS`, `$SHAPES`, `$WORLD`), and `|>` pipe compatibility rules.

### Empirical 10-Verb Taxonomy (Measured Across 566 Historical Pins)
| Verb | Hits (566) | Purpose |
| :--- | ---: | :--- |
| `FIX_CLIP_BUG` | 168 | Colliders, clipping, control freezes, clearance |
| `ADD_LORE` | 153 | Dialogue, landmarks, inspectable world clues |
| `MOVE_PLACE` | 146 | World coordinates and doorway clearance |
| `OPT_VARIANTS` | 139 | 3-4 auditionable design options before commit |
| `KITBASH` | 139 | Fuse staged `$CARRY` assets into one GLB |
| `MODIFY_3D` | 137 | Sculpt/reshape existing `.glb` assets |
| `CREATE_3D` | 137 | New procedural/Blender `.glb` asset |
| `AUDIO_TUNE` | 69 | SFX, footsteps, voice palettes, loops |
| `LIGHT_MOOD` | 25 | Local lighting, emissives, fog presets |
| `RETEXTURE` | 18 | PBR/palette swaps and de-lit textures |

### Example Pipelines
```hli
CREATE_3D(stone_lantern.glb) + REFS[$REFS] + SHAPES[PROPORTION(lantern_env)] @STRICT_REF @GROUND_Z0
  |> RETEXTURE($TARGET, assets/pbr/dark_stone, REGION((0, 0.25, 0), 0.30, base_stone))
  |> MOVE_PLACE($TARGET, (0.312, 0.845, -0.434), zone_alpha) @NO_CLIP @INSPECTABLE
  |> ADD_LORE($TARGET) @CONCISE_VOICE
  | "Craft stone lantern near courtyard steps with a short inspect line"
```

### Real-Time Host Loop Architecture (Context)
`DuckHLI v2.0` was designed to drive a 5-layer localhost real-time game-dev stack (standalone Godot 4.8 Studio console `22,877` LOC, bridge/FIFO gateway `:17421`, Studio Co-Pilot TCP `:17422`, live in-game TCP runtime `:17423` `5,575` LOC, warm headless Blender 5.3 HTTP daemon `:17424` `932` LOC removing ~11s cold starts, and a zero-dependency `preflight_gate.py` `575` LOC).

### Quick Start
```bash
python hli_parser.py --test
python hli_parser.py "CREATE_3D(stone_lantern.glb) @GROUND_Z0 |> MOVE_PLACE(\$TARGET, zone_alpha@(12, 0, -4)) |> ADD_LORE(\$TARGET) @INSPECTABLE"
```

## License
MIT License. See [LICENSE](./LICENSE).
## Links

- GitHub Profile: [github.com/qu4cklabs](https://github.com/qu4cklabs)
- Lab Log (Dev Blog): [quacklabs.dev/blog](https://quacklabs.dev/blog)
- Hugging Face Org: [huggingface.co/qu4cklabs-org](https://huggingface.co/qu4cklabs-org)
- LinkedIn: [linkedin.com/in/darcy-maloney](https://www.linkedin.com/in/darcy-maloney/)
- Sibling Repos: [local-token-saver](https://github.com/qu4cklabs/local-token-saver) | [godot-smash](https://github.com/qu4cklabs/godot-smash)
