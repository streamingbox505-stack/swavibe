# Swavibe → MP4 → Hugging Face

## 1. Secrets (Settings → Secrets and variables → Actions → Secrets)
| Secret | Maelezo |
|---|---|
| `SWAVIBE_COOKIE` | Cookie ya akaunti yako uliyoingia swavibe.com (`jina=thamani; ...`) |
| `SWAVIBE_AUTHORIZATION` | Badala ya cookie, kama API inatumia `Bearer ...` |
| `HF_REPO_1` / `HF_TOKEN_1` | Dataset ya kwanza (mf. `jaynes-studio/movie2`) na token yake ya write |
| `HF_REPO_2..4` / `HF_TOKEN_2..4` | Akaunti nyingine tatu |
| `DESTINATION_CONFIRMED` | `yes` ukishahakiki repo. Bila hii hakuna kinachoandikwa HF |

Repo lazima ziwe zimeshaundwa. State, manifest na ripoti vinakaa kwenye **HF_REPO_1**, hivyo usibadilishe nafasi yake.

## 2. Kuendesha (Actions → Swavibe Converter → Run workflow)
1. `discover`: inaorodhesha folder na video, haipakii video.
2. `test`: video moja hadi MP4 → upload → manifest read-back. Ikishindwa run inakuwa nyekundu.
3. `convert`: kazi kamili. Ikipita, weka **Variable** `SCHEDULE_MODE=convert` ili ratiba (kila saa 5) i-convert.

## 3. Mipaka
- Kwa run moja: movie 100 na episodes 1000 (zilizofanikiwa). Run inasimama baada ya saa ~4:45, kwa hiyo huenda idadi hiyo isifikiwe; inaendelea run ijayo.
- Kila repo: 6.8 TB, kisha inayofuata. Badilisha kwa env `REPO_LIMIT_TB`, `MAX_MOVIES`, `MAX_EPISODES` kwenye workflow.

## 4. Matokeo (HF_REPO_1)
- `manifest/serving.json`: muundo ule ule wa serving yako (unaunganishwa, haufuti)
- `manifest/export.json`: orodha bapa: title, dj, type, season, episode, part, repo, path, url
- `reports/errors-latest.json` na `reports/errors/<run>.json`: makosa ya movie, series, na `needs_review`
- `reports/latest.json`, `state/state.json.gz`

## 5. needs_review
Andika kwenye `overrides.json`:
`{"<video_id>": {"title": "Jina", "type": "series", "season": 1, "episode": 4}}`

## Kabla ya kuanza
- **Ruhusa:** hakikisha Swavibe na wenye maudhui wamekuruhusu kunakili na kusambaza.
- **HF:** akaunti ya bure ina private 100 GB tu; TB 6.8 inahitaji mpango wa kulipia au public kwa hisani ya HF. Kagua: https://huggingface.co/docs/hub/storage-limits
- **GitHub:** repo private ina dakika chache za bure (takriban 2000/mwezi); run za saa 5 zitazimaliza haraka.

## Haijahakikiwa bado
- Login na response halisi ya `/playback` (field `downloadUrl`/`streamUrl`)
- Upload halisi ya HF (tests zinatumia HF bandia)
- Kwa HLS, ffmpeg yenyewe inapakua segments; redirect za segments hazikaguliwi moja moja.

Converter **haijakamilika** mpaka `test` ipite.
