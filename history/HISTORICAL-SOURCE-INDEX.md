# Recovered historical source inventory (RC27–RC60)

This dated RC27–RC60 comparison is historical; the [complete exact source index](release-index.json) and [full manifest history](production-manifest-history.json) now cover the expanded recovery. For current state use [DEVELOPMENT.md](../DEVELOPMENT.md). This is a machine-derived comparison of exact archived source snapshots. Hashes were checked against recovered release metadata. Changed symbol names are evidence of code differences, not a retroactive claim about runtime deployment or test results. Skipped RC numbers are not invented releases. See the versioned fixture for full builder/test source.

## RC27
- Exact dashboard SHA-256: `9112eb4c5e1bd5b926d77d29d13eb186aa33c0b07df15556f5e75787b2d47575`
- Fixture source: `rc27.py`

## RC28
- Exact dashboard SHA-256: `6296acb3c6e1c48a2ee5a497d989df40ea51670070c6b420f9a9a82ff9ff5afa`
- Fixture source: `rc28.py`
- Added: `RC28_WORKER_CODE`, `RC28_WORKER_SHA`, `rc28_module`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `Handler`, `ai_post`, `evidence_snapshot`, `evidence_zip`
- Removed: none

## RC29
- Exact dashboard SHA-256: `4fe5d4e816fc861a3588749d5cf3ce0396289604a3a6f260a231229d3e46f1ba`
- Fixture source: `rc29.py`
- Added: `RC29_READBACK_APPEND`, `rc29_final_validation`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `HTML`, `ai_post`, `connector_code`, `connector_probe`, `connector_verify_readback`, `evidence_snapshot`, `evidence_zip`
- Removed: none

## RC30
- Exact dashboard SHA-256: `e07afd2c8cf69c1c854d5749fe1f66725c0c3a564af45b46cf2251b17066d3a2`
- Fixture source: `rc30.py`
- Added: `RC30_LIVE_CODE`, `RC30_LIVE_SHA`, `RC30_PREVIOUS_HELPER`, `RC30_UPDATE_CODE`, `RC30_UPDATE_SHA`, `rc30_storage_status`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `SR_CONNECTOR_HELPER`, `ai_post`, `connector_code`, `evidence_snapshot`, `evidence_zip`, `sr18_base`, `sr_pair`
- Removed: none

## RC31
- Exact dashboard SHA-256: `9cea71fc63d1bba2fc564b1a81784aa0fffe441daa876aa32e14c61ddd61f6ac`
- Fixture source: `rc31.py`
- Added: none
- Changed: `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `Handler`, `evidence_snapshot`, `evidence_zip`, `save_active`
- Removed: none

## RC32
- Exact dashboard SHA-256: `d45c0169e68038cf2ba6ba8f2368ffee999ed562b9a247a6a94215cccaa1a78b`
- Fixture source: `rc32.py`
- Added: none
- Changed: `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `Handler`, `ShadowIndex`, `active_queue`, `evidence_snapshot`, `evidence_zip`
- Removed: none

## RC33
- Exact dashboard SHA-256: `b4c152cb557770b2210d22101385516cec996e4b37f454e48ac43c840798d4f6`
- Fixture source: `rc33.py`
- Added: `QUICK_FILE`, `RC33_CODE`, `RC33_SHA`, `quick_queue`, `quick_save`, `quick_spans`, `quick_store`, `quick_write`, `rc33_results`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `Handler`, `ai_post`, `evidence_snapshot`, `evidence_zip`
- Removed: none

## RC34
- Exact dashboard SHA-256: `0e33fe8ef17d1a096906a1c3900e7c7fe4df1c89b772c55bf9439eacd5e45d0e`
- Fixture source: `rc34.py`
- Added: none
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `HTML`, `RC33_CODE`, `RC33_SHA`, `evidence_snapshot`, `evidence_zip`, `rc33_results`
- Removed: none

## RC35
- Exact dashboard SHA-256: `cfd66154d6b56d8551441ef86d4ed4c38916ad0dbb46dd749193c3815cc846ef`
- Fixture source: `rc35.py`
- Added: none
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `HTML`, `RC33_CODE`, `RC33_SHA`, `evidence_snapshot`, `evidence_zip`, `rc33_results`
- Removed: none

## RC36
- Exact dashboard SHA-256: `5246c20ef62a9c97d59ead41e11489b761eeb12ab53d48daeb60cd2679b421bb`
- Fixture source: `rc36.py`
- Added: `archive_boot`, `archive_fingerprint`, `archive_status`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `RC33_CODE`, `RC33_SHA`, `ai_post`, `evidence_snapshot`, `evidence_zip`, `main`
- Removed: none

## RC37
- Exact dashboard SHA-256: `9ec11ae2678608478ed3c1197466c498e59e4546002266bf7460e73d992a91d3`
- Fixture source: `rc37.py`
- Added: `key37`, `queue37`, `read37`, `sync37`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `Handler`, `RC33_CODE`, `RC33_SHA`, `evidence_snapshot`, `evidence_zip`, `quick_save`
- Removed: none

## RC38
- Exact dashboard SHA-256: `3f605f537ad088f1c46f889ca24cec7b3b5145bbb1c5652e94c5ba26a124df23`
- Fixture source: `rc38.py`
- Added: `backfill38`, `focus38`, `wait38`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `archive_boot`, `evidence_snapshot`, `evidence_zip`, `quick_save`, `sync37`
- Removed: none

## RC39
- Exact dashboard SHA-256: `7f69267f092adba263c934c58a6e9437c5314e83397dfc723b6b82c05f4d9f13`
- Fixture source: `rc39.py`
- Added: `score39`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `RC23_WORKER_CODE`, `RC23_WORKER_SHA`, `RC33_CODE`, `RC33_SHA`, `evidence_snapshot`, `evidence_zip`, `read37`, `sync37`
- Removed: none

## RC41
- Exact dashboard SHA-256: `718f366a5a9ec26396c4e8b00636085679130b50ee338c29ba4e3afb785845e8`
- Fixture source: `rc41.py`
- Added: `UPDATE41`, `automate41`, `due41`, `gate41`, `next41`, `publish41`, `ready41`, `release41`, `reviews41`, `screen41`, `status41`, `update41`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DogValidation`, `HTML`, `RC33_CODE`, `RC33_SHA`, `ShadowIndex`, `evidence_snapshot`, `evidence_zip`, `main`, `score39`, `sr_reserved`
- Removed: none

## RC42
- Exact dashboard SHA-256: `281acc97a600bb870c405bfa45126fbdfe7d477dff04ef52b83fcc484c22718c`
- Fixture source: `rc42.py`
- Added: `audit42`, `dog42`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `HTML`, `RC33_CODE`, `RC33_SHA`, `evidence_snapshot`, `evidence_zip`, `release41`, `sync37`
- Removed: none

## RC43
- Exact dashboard SHA-256: `f565807860e55ed8bdce335b6ea836418b78cf00430a34cca60b168018c6a8d4`
- Fixture source: `rc43.py`
- Added: `barkprint43`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `HTML`, `RC29_READBACK_APPEND`, `RC33_CODE`, `RC33_SHA`, `automate41`, `connector_catalog_verified`, `connector_code`, `connector_install`, `connector_probe`, `evidence_snapshot`, `evidence_zip`, `release41`
- Removed: none

## RC47
- Exact dashboard SHA-256: `391ad8468c9bb7e51a45db08fc313730f5b96fd136d249a7482966eeb4d2f251`
- Fixture source: `rc47.py`
- Added: `DASHBOARD_VERSION`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `HTML`, `RC33_CODE`, `RC33_SHA`, `evidence_snapshot`, `evidence_zip`, `release41`
- Removed: none

## RC48
- Exact dashboard SHA-256: `59fc30d9660c4375415cc4e374da572b01905300e4c92702069fcea11259a71e`
- Fixture source: `rc48.py`
- Added: none
- Changed: `AI_CURRENT_JS`, `DASHBOARD_VERSION`, `RC33_CODE`, `RC33_SHA`, `release41`
- Removed: none

## RC49
- Exact dashboard SHA-256: `c78be152d1683c6ef44001d49cc571af8725aae392ac42f96f2b647723f65612`
- Fixture source: `rc49.py`
- Added: `probe49`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `AI_JS`, `DASHBOARD_VERSION`, `DogValidation`, `Handler`, `RC33_CODE`, `RC33_SHA`, `ai_get`, `queue37`, `quick_save`, `release41`, `sync37`
- Removed: none

## RC50
- Exact dashboard SHA-256: `1aca745d3746d15b7e555a6e73d051aa8142fab71fb7ccdebdcaa0d0bd0b9293`
- Fixture source: `rc50.py`
- Added: none
- Changed: `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `backfill38`, `probe49`, `queue37`, `read37`, `release41`, `sync37`
- Removed: none

## RC51
- Exact dashboard SHA-256: `dc8da6fb122d5556339b1c05ad3a78aa0ebc4f4c1ecccbbf1fb5207292f50353`
- Fixture source: `rc51.py`
- Added: `borderline51`, `probe51`
- Changed: `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `DogValidation`, `probe49`, `queue37`, `quick_queue`, `quick_save`, `release41`, `sync37`
- Removed: none

## RC52
- Exact dashboard SHA-256: `76d2828588195264234491976cc9a5b4cd9e35efa0ec849c6a37de2400342890`
- Fixture source: `rc52.py`
- Added: `isolated52`
- Changed: `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `borderline51`, `release41`
- Removed: none

## RC53
- Exact dashboard SHA-256: `295f276df10c13816b3b707a06aa4e0b037383135bb6eeb8a5aa4046a582468e`
- Fixture source: `rc53.py`
- Added: `inventory53`, `offsets53`, `progress53`, `repeats53`, `status53`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `DogValidation`, `Handler`, `active_queue`, `historical_queue`, `quick_queue`, `quick_save`, `release41`, `sync37`
- Removed: none

## RC54
- Exact dashboard SHA-256: `3ee20ba2bd26ba71cc3747c7c34f2c05f4830407ca58813210d733f77a3d7d54`
- Fixture source: `rc54.py`
- Added: none
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `RC33_CODE`, `RC33_SHA`, `release41`
- Removed: none

## RC55
- Exact dashboard SHA-256: `1ea5c70e58f48fb0a4c040f86f58639db7959f0ee2e146aab0c682edfd74aa03`
- Fixture source: `rc55.py`
- Added: `V_COMPARE55`, `audit55`, `key55`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `release41`, `sync37`
- Removed: none

## RC56
- Exact dashboard SHA-256: `e4ac733ef2a3538813fb5e4a74cdb533b946fa2090e0f75810de2b9f10baa3ac`
- Fixture source: `rc56.py`
- Added: `gaps56`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `RC33_CODE`, `RC33_SHA`, `audit55`, `release41`
- Removed: none

## RC57
- Exact dashboard SHA-256: `9a4561fcce74c3066c406e0e19cb2574dd74780982ef03a2a12e9d9dae1f78ea`
- Fixture source: `rc57.py`
- Added: `trace57`
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `audit55`, `release41`
- Removed: none

## RC58
- Exact dashboard SHA-256: `a5a7d2f7292bece247fb7b3c10349924e569a722d0f1c1d228a75fd7f4bce0e9`
- Fixture source: `rc58.py`
- Added: none
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `RC33_CODE`, `RC33_SHA`, `release41`
- Removed: none

## RC59
- Exact dashboard SHA-256: `5ddc7b003dda537a3437c7ad7e19cfb43c311ec8fdde50575d938c8d98b7b936`
- Fixture source: `rc59.py`
- Added: `current59`, `source59`
- Changed: `AIManagement`, `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `audit55`, `release41`
- Removed: none

## RC60
- Exact dashboard SHA-256: `75d7aa9c4993eeca0702f1a0ce0021f652b9c1368d17358ed9f497534798c13d`
- Fixture source: `rc60.py`
- Added: none
- Changed: `AI_CURRENT_JS`, `AI_CURRENT_MARKUP`, `DASHBOARD_VERSION`, `RC33_CODE`, `RC33_SHA`, `release41`
- Removed: none

