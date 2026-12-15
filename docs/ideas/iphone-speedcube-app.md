# Idea: speed cube trainer as a native iPhone app

**Status:** idea only. Nothing has been built.
**Recorded:** 17 Nov 2026
**Related:** the web speed cube section on branch `feat/speed-cube-training`
(commits 38bec06 and ccd3ff0)

## The question

> If I was to make the speed cubing training an application that ran on my iPhone and
> used Apple vision to use the local camera is this possible and what are the limits with
> such an approach

## Short answer

Yes. It can run fully on the phone, with no server and no network. The current trainer is
Python plus browser JavaScript, so the core must be rewritten in Swift. It does not carry
over as it is.

## What it would take

| Piece now | On iPhone |
| --- | --- |
| Python model, validation and CFOP solver (`speedcube/*.py`, about 900 lines) | Port to Swift. It is plain logic with no Python libraries, so the port is mechanical, and Swift runs it much faster. The 28 existing tests become the spec. |
| Kociemba comparison (a Python dependency) | Port it, or drop it. CFOP is what a person actually learns. |
| Camera scan in the browser, with colours calibrated against the centres | AVFoundation for the camera. Apple Vision's rectangle detection can find the cube face. The app then samples the 9 stickers itself. |
| 3D playback in the browser | SceneKit or RealityKit |

## Limits and risks

1. **Vision has no cube detector.**
   - It finds rectangles, faces and text, but nothing that recognises a cube or its
     sticker colours.
   - Classifying the colours is our own code, or a small Core ML model we would train.
2. **Lighting is the hard part.** Most misreads come from:
   - red vs orange and white vs yellow under warm indoor light;
   - glare on glossy stickers;
   - the camera's automatic white balance.

   What helps:
   - lock exposure and white balance after the first face;
   - calibrate against the centre stickers, as the web version already does;
   - keep tap-to-fix.

   Even then, expect an occasional sticker to need correcting.
3. **Scanning is still six faces, one at a time.** A face guide and orientation prompts
   make it quick, but it is not a single snapshot.
4. **Watching a solve live is much harder.**
   - Detecting each turn as it happens fails on hands covering the cube, motion blur at
     speed-cubing speeds and fast rotations. That is research-grade work.
   - For move-by-move feedback or split times, a Bluetooth smart cube is the reliable
     route, because it reports every turn itself.
5. **Testing needs a real iPhone.** The iOS Simulator has no camera, so it can only test
   photo import.
6. **Distribution:**
   - A free Apple ID can install the app on your own phone. The install expires after
     7 days and has to be redone from Xcode.
   - The $99/year Apple Developer Program gives permanent installs, TestFlight and the
     App Store.
   - "Rubik's" is a trademark, so it cannot appear in the app's name on the App Store.

## Alternative with no port

Run the web version's camera scan in Safari on the iPhone.

- Safari only allows the camera on HTTPS pages, so the reviewer would need HTTPS on the
  local network.
- It loses Apple Vision and native camera control, so colour accuracy would probably be
  worse.

## Recommendation

- Build a native SwiftUI app in its own repository, separate from Algorithm 54. That also
  keeps the cube details away from the models being tested there.
- Porting the solver to Swift is the low-risk part. Most of the effort and tuning would go
  into reading colours in real lighting.

## Suggested first prototype

1. Port the model, validation and CFOP solver to Swift, with XCTest cases that mirror
   `tests/test_speedcube.py`.
2. Add live camera scanning:
   - a 3×3 overlay and a guide through the six faces;
   - exposure and white balance locked after the first face;
   - colours classified against the centre stickers in Lab or OKLab colour space;
   - tap-to-fix, and photo import as a fallback.
3. Show the solution step by step with explanations, and play it back in 3D.
4. Write a README covering how to install on your own iPhone with a free Apple ID versus
   the paid program.
