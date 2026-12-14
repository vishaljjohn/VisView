---
title: Credits and licences of third-party code, models and data
summary: Everything VisView uses that someone else made — bundled code and data, models downloaded when you press Install, map tiles, and projects whose ideas were borrowed — with each licence.
keywords: credits, immich, clip, multilingual, paddleocr, xmp, unsplash, isnet, u2net, geonames, licences, licenses, attribution, third party, open source, models, leaflet, natural earth, openstreetmap, opencv, yunet, sface
---

# Credits

VisView itself is under the MIT licence (`LICENSE`). It stands on the work of many others: thank you.

## Included in this repository
| What | By | Licence | Used for |
|---|---|---|---|
| [Leaflet](https://leafletjs.com) 1.9.4 (`web/vendor/leaflet.*`) | Vladimir Agafonkin, CloudMade and contributors | BSD-2-Clause | maps |
| [QR Code Generator](https://github.com/kazuhikoarase/qrcode-generator) (`web/vendor/qrcode.js`) | Kazuhiko Arase | MIT | the Wi-Fi upload QR code ("QR Code" is a trademark of DENSO WAVE) |
| [Natural Earth](https://www.naturalearthdata.com) countries and populated places (`web/vendor/world.json`) | Natural Earth | public domain | the offline world map, offline place names |

## Downloaded only when you press Install (never bundled)
| What | By | Licence | Used for |
|---|---|---|---|
| [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) face detector | Shiqi Yu et al. (OpenCV Zoo) | MIT | finding faces on Windows/Linux |
| [SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface) face recognition | Yaoyao Zhong et al. (OpenCV Zoo) | Apache-2.0 | face prints on Windows/Linux |
| [OpenAI CLIP](https://github.com/openai/CLIP) ViT-B/32, [ONNX export](https://huggingface.co/Xenova/clip-vit-base-patch32) from Transformers.js (downloaded on Install) | OpenAI; ONNX export: Xenova (Hugging Face) | MIT | search by description on Windows/Linux; the tokenizer in `scanner/clip.py` is a port of CLIP's `simple_tokenizer.py` (MIT) |
| [ISNet general-use](https://github.com/xuebinqin/DIS) (downloaded on Install) | Xuebin Qin et al.; ONNX by [rembg](https://github.com/danielgatis/rembg) | Apache-2.0 | select subject on Windows/Linux |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) PP-OCRv5 mobile detection + recognition, [official ONNX exports](https://huggingface.co/PaddlePaddle) (downloaded on Install) | PaddlePaddle | Apache-2.0 | text in photos on Windows/Linux; the pre- and post-processing in `scanner/ocr.py` follows PaddleOCR's and [RapidOCR](https://github.com/RapidAI/RapidOCR)'s (Apache-2.0), which Immich also uses |
| [clip-ViT-B-32-multilingual-v1](https://huggingface.co/sentence-transformers/clip-ViT-B-32-multilingual-v1) (downloaded on Install) | Nils Reimers, sentence-transformers (UKP Lab) | Apache-2.0 | search in 50+ languages on Windows/Linux; its WordPiece tokenizer in `scanner/mclip.py` is a port of BERT's (Apache-2.0) |
| [U²-Net human segmentation](https://github.com/xuebinqin/U-2-Net) (downloaded on Install) | Xuebin Qin et al.; ONNX by rembg | Apache-2.0 | select people on Windows/Linux |
| [GeoNames](https://www.geonames.org) places with 500+ people (`web/vendor/towns.tsv.gz`, built by `tools/make_towns.py`) | GeoNames | CC BY 4.0 | offline town, region and country names on Windows/Linux |
| [MobileCLIP](https://github.com/apple/ml-mobileclip) (Core ML) | Apple | see its model licence | search by description (Mac) |
| [GFPGAN](https://github.com/TencentARC/GFPGAN) v1.4 | TencentARC | Apache-2.0 | Enhance › Unblur faces (Mac) |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) x4plus | Xintao Wang | BSD-3-Clause | Enhance › upscaling (Mac) |
| [DDColor](https://github.com/piddnad/DDColor) Tiny | piddnad | Apache-2.0 | Enhance › Add colour (Mac) |
| [LaMa](https://github.com/advimman/lama) | advimman | Apache-2.0 | Enhance › Erase (Mac) |
| Core ML conversions of the four above | huggingface.co/mlboydaisuke | as the originals | |
| [mflux](https://github.com/filipstrand/mflux) | Filip Strand | MIT | AI editing runner (Mac) |
| FLUX.2 Klein 4B | Black Forest Labs | see its model card | AI editing (Mac) |
| [AdaFace](https://github.com/mk-minchul/AdaFace) (optional second face print) | Minchul Kim et al. | MIT code; the WebFace12M weights are for non-commercial use | experimental face matching (Mac) |
| [ffmpeg](https://ffmpeg.org) static build (optional add-on) | FFmpeg developers | LGPL/GPL | playing old video formats (Mac) |

## Models bundled with the Mac app (`models/`)
Core ML models included in this repository and copied into the Mac app by `mac/build_app.sh`.
| What | By | Licence | Used for |
|---|---|---|---|
| [Marqo/nsfw-image-detection-384](https://huggingface.co/Marqo/nsfw-image-detection-384) (`nsfw.mlpackage`) | Marqo | Apache-2.0 | nudity check, first pass |
| [AdamCodd/vit-base-nsfw-detector](https://huggingface.co/AdamCodd/vit-base-nsfw-detector) (`nsfw2.mlpackage`) | AdamCodd | Apache-2.0 | nudity check, second pass |
| [OSNet-AIN x1.0](https://github.com/KaiyangZhou/deep-person-reid) (`osnet_ain.mlpackage`) | Kaiyang Zhou | MIT code; the MSMT17-trained weights inherit that dataset's terms (research use) | "same clothes, same moment" face placing |

## Services and map tiles (fetched as you browse, cached on your computer)
- Map: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL). Satellite: Esri World Imagery
  (© Esri and its data providers). Terrain: [OpenTopoMap](https://opentopomap.org) (CC-BY-SA). Their usage policies apply;
  VisView never downloads tiles in bulk.
- On a Mac, place names come from Apple's geocoder (once per ~1 km area) and faces, things and text from Apple's Vision framework;
  searches in other languages are translated on the Mac by Apple's Translation framework.

## README screenshot
The photos in `docs/screenshot.jpg` (and the demo library it was taken from) are from [Unsplash](https://unsplash.com) via [Lorem Picsum](https://picsum.photos)
(Unsplash License); their dates and places are made up for the demo. Photographers of the photos shown: Austin Neill, Christopher Sardegna, Cierra, Paul Jarvis, Rafael Souza.

## Ideas
- [Facet](https://github.com/ncoevoet/facet) (MIT): sticky identities, merge suggestions and "needs naming" in face grouping.
- [Immich](https://github.com/immich-app/immich) (AGPL-3.0), the open-source self-hosted photo server and VisView's biggest
  inspiration: the phone backup design (pick albums/photos, skip what the server has by checksum, Wi-Fi only), the choice
  of CLIP ViT-B/32 for search off the Mac and its ONNX export, multilingual search models, PP-OCR for text in photos,
  star ratings and captions written to XMP sidecars (the fields Immich writes), the locked folder, and shared links.
  VisView is not a fork of Immich and includes none of its code (its licence would not allow MIT): the features were
  written anew after studying Immich's source and documentation. VisView also answers the part of Immich's published
  server API (its OpenAPI description) that the official Immich phone app uses to log in and back up, so that app can
  back up to VisView and browse it (`plugins/immichapi.py`, `plugins/immichlib.py`); the app itself is Immich's and is installed from the app stores.
- More projects that were studied, and what was taken from each: `docs/ideas-from-open-source.md`.
