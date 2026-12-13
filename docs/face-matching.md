---
title: Face matching models compared
summary: Apple's Vision face print vs AdaFace, ArcFace, InsightFace and FaceNet on this library; why Apple stays the default, what was kept (one person per frame, same clothes in the same moment, mixed-group questions, quick naming of loose faces), and how to turn on the optional AdaFace print.
keywords: faces, quick name, loose faces, tiny groups, grouping, split, mixed groups, clothing, osnet, moments, adaface, arcface, insightface, facenet, embeddings, clustering, video faces, evaluation
---

# Face matching models compared (7 Dec 2026)

## How Google and Apple group faces

- **Google Photos**: face models (numeric prints), similarity between them, plus photos taken close together in time and
  matching clothing when a face is hidden.
- **Apple Photos** (machinelearning.apple.com/research/recognizing-people-photos): face + upper-body prints. Upper body is
  compared only within one "moment". A greedy pass, then agglomerative clustering for recall.

## Test set

2,455 photos with exactly one face and exactly one Google Photos tag (22 people, independent of this app's grouping).
Google's tags had one mistake: one person was tagged under two different names (merged for scoring). Faces were aligned on
5 Vision landmarks to the standard 112 px ArcFace layout, from the stored 200 px face thumbnails. Apple's print came from the
originals, which slightly favours Apple.

| model | pairs found at 1-in-10,000 false matches | grouping F (precision / recall) |
|---|---|---|
| Apple Vision face print (current) | 54% | 0.863 (0.939 / 0.798) |
| AdaFace IR-101, WebFace12M | **69%** | 0.894 (0.916 / 0.872) |
| ArcFace IR-101, WebFace4M (CVLFace) | 59% | 0.879 |
| InsightFace buffalo_l w600k_r50 | 49% | 0.867 |
| InsightFace antelopev2 glintr100 | 47% | 0.876 |
| FaceNet (VGGFace2) | 0% | 0.715 |
| Apple + AdaFace (average of both scores) | — | **0.897 (0.982 / 0.825)** |

## In the real grouping (Cluster.swift), the gain disappeared

With both prints and thresholds mapped to the same false-match rate, full regrouping scored F 0.923 vs 0.931 for Apple
alone on the labelled photos. On videos it matched 95 more faces, but a contact sheet showed many of them were wrong.

- Faces too blurry to recognise all look alike to AdaFace: they gather around one "unrecognisable" point (Deng et al.
  2019). Its centre = the average AdaFace print of faces with Vision quality < 0.08. Faces with cosine > 0.18 to it are
  blurry; they keep only Apple's print and can't start a group. This removed the worst mix-ups, but it still didn't win.
- The limit for videos is the faces themselves (motion blur, ~50–125 px): no model identifies them reliably.

**Decision**: Apple's print stays the default. The AdaFace code (src/FaceModel.swift) is kept and is used only if
the Core ML file exists:
`~/Library/Application Support/VisView/models/adaface/adaface_ir101.mlpackage` (or `FG_FACE_MODEL`).
Then `bin/facegroups faceprints2` fills in the prints (about 45 faces/s, from thumbnails), and grouping uses both.
The model was converted from huggingface.co/minchul/cvlface_adaface_ir101_webface12m with coremltools
(FP16, 125 MB, matches PyTorch at cosine 0.9999). Licence: MIT code, but the WebFace12M weights are for non-commercial use.

## Kept

- **One person per frame**: two faces in the same photo or video frame are never the same person (fixed 366 faces).
- **Tried and dropped**: a lower bar inside one video ("moment"). The stats looked good (94%) only because they compared
  against video groups that already had mistakes; by eye, many wrong.

## Same clothes in the same moment (added 7 Dec 2026)

Clothing print: OSNet-AIN x1.0 person re-identification (deep-person-reid, MIT, MSMT17 weights), Core ML, 4.6 MB in
`models/`. Crop = from just above the face to about the waist (5.5 face heights); none for close-ups. New faces get it
while scanning; older ones fill in during regroups (at most 4 minutes each time) or with `bin/facegroups bodyprints`.

On Google-tagged faces, pairs of photos taken within 3 hours:

| face similarity | pairs | same person | with clothing ≥ 0.70 |
|---|---|---|---|
| 0.70–0.80 | 1,187 | 44% | 196 pairs, 99% |
| 0.74–0.80 | 572 | 78% | 191 pairs, 100% |

Rule (`clothesPass` in src/BodyModel.swift, after the normal attach step): a face with no person that is blurry, small or
turned away (not a "core" face) joins person P if, within 3 h, a face of P has face similarity ≥ 0.72 and clothing ≥ 0.72,
no other person qualifies, and P's average face is the closest of everyone's. Two rounds. One person per frame still holds.

Checked by eye on contact sheets (the lesson from moment relaxation):
- Looser first version (any face, no closest-person check): ~10–15% wrong. Mistakes were older relatives joined to a
  younger family member in similar clothes, and sharp faces that face matching had already rejected.
- Final rule: placed 453 more faces (F 0.931 → 0.93–0.935 on tagged faces, run-to-run noise ±0.005). The remaining
  mistakes on the sheets followed groups that were already mixed before (burst shots of one man in another man's group).
  Turn off with `FG_CLOTHES=0`; thresholds `FG_CLOTHES_FACE`, `FG_CLOTHES_SIM`.

## "Are these two different people?" (added 7 Dec 2026)

A group that already mixes two people pulls more wrong faces in (clothing and attach steps follow the group). After every
regroup, `findSplits` (src/SplitCheck.swift) splits each person's clear faces in two (2-means on the face print) and flags
the person if the halves are almost unconnected: at most 1% of cross pairs reach the grouping link similarity, and at least
half the clear faces have no such match on the other side. A true single person stays one connected blob even across years.
Groups where the user confirmed faces on both sides are skipped. About 2 s for 37,000 faces.

Flagged people become the first questions in **Is this them?** (two rows of faces). "Yes, split them" moves the second half
to a new unnamed person (faces locked there, rejected from the old one, and the two never auto-merge). "No, same person" is
remembered and asked again only after the group grows by half. Nothing is split automatically.

By eye on this library (18 flagged): most were two people (two men in one group, an actor with a lookalike, two women,
cartoon/goggle false faces); a few were one child at very different ages, which is why it stays a question.
Checked end to end on a copy: split, regroup, the split held and the new person kept gaining matching faces.

## Quick naming for loose faces and tiny groups (added 7 Dec 2026)
- After the regroup, 5,095 faces were in no group and 359 groups had ≤ 5 faces: mostly blurry, side-on or video faces.
  A new model didn't help (above), so `src/QuickName.swift` makes suggestions for the ⚡ Quick name page instead.
- A face's score for a person: the mean of its 3 best similarities to that person's clear faces (≤ 300 per person,
  spread over the years). Loose faces are bundled with look-alikes (leader clustering at 0.75), so one click names many.
- Tiny groups: each face votes for its best person (not one the user said is different); the group gets the winner.
- Thresholds from contact sheets: ≥ 0.80 mostly right ("Is this …?"), 0.75–0.80 about half ("Maybe …?"), below no guess.
  `quicknames --eval` (leave-one-out on known faces) is optimistic: 94 % right at 0.80–0.85.
- Only faces that themselves point at the suggestion start selected; the rest of the bundle can be clicked in.
- After answers, the page asks for a refresh: 6 s after the last answer `quicknames` runs again (~3 s), so a newly
  named person pulls in more faces; the list starts over with the new suggestions.
