<p align="center">
  <img src="desktop/screenshots/panel1.png" alt="BronchoRoute — plan transbronchial routes from chest CT" width="72%">
</p>

<h1 align="center">BronchoRoute</h1>

<p align="center">
  <strong>Plan transbronchial routes from chest CT — locally, on macOS.</strong><br>
  Research and education tool · Not a medical device · CT data stays on the Mac
</p>

<p align="center">
  <a href="#run-from-source"><strong>Install</strong></a> ·
  <a href="#panels"><strong>Viewer panels</strong></a> ·
  <a href="#controls"><strong>Controls</strong></a> ·
  <a href="#licence"><strong>Licence</strong></a>
</p>

> **Research and education tool.** Not a medical device. Not for diagnosis or
> treatment decisions. CT data and processed Cases stay on the Mac; nothing is
> uploaded.

## Demo

<p align="center">
  <img src="desktop/demo/bronchoroute-demo.gif" width="72%">
</p>

BronchoRoute opens a chest CT Archive, segments the airway tree, and lets you
plan a transbronchial route to a peripheral lung lesion. You preview the plan in
four coordinated panels and export an image, PDF report, video, or orbit.

## What it does

- Segments airways, lobes and vessels from a chest CT Archive on-device.
- Builds a patient-space airway graph and mesh model of the airway tree.
- Select a detected nodule or use **Additional nodules** to mark a point on CT.
  Selecting a nodule recalculates the route and updates its length,
  generation, target gap and branch points.
- Previews the plan in four panels (CT panes, 3D, topology, endoluminal) with
  detected and manually marked nodules.
- Exports images, PDF reports, video recordings, and orbit paths.
- Keeps a local Case Library so a processed Case reopens without reprocessing.

## Requirements

- Apple Silicon
- macOS 14 or later
- 16 GB of memory recommended
- `uv` (Python 3.12) and Node.js for development

## Run from source

```sh
cd pipeline
uv sync
cd ../desktop
npm install
npm start
```

`npm start` opens the desktop shell, which starts the Python sidecar. The first
segmentation downloads model weights onto the Mac. Dev mode uses the weights
already on the machine; a packaged app downloads them on first use.

## Panels

### 1 · CT panes

Three synchronised orthogonal slices — axial, coronal and sagittal — with
crosshairs aligned to one position, oriented slices, and the segmented airway
centrelines overlaid in blue.

<p align="center">
  <img src="desktop/screenshots/panel1.png" alt="BronchoRoute CT panes" width="80%">
</p>

- `A` airway mask · `R` route · `L` lesion · `V` route-target view
- Click to mark a node in any pane
- Mouse wheel to scroll slices
- Shift-drag to adjust window/level

### 2 · Anatomical 3D

The airway tree in 3D with the planned route highlighted against the muted
unselected branches, plus case metrics and the route target summary.

<p align="center">
  <img src="desktop/screenshots/panel2.png" alt="BronchoRoute Anatomical 3D" width="80%">
</p>

- `E` estimated airway · `D` distance to selected target · `V` view presets
- Depth slider from trachea to distal airways
- Select a detected or additional nodule to change the route target
- Renderer switch (`1`–`4`) and exports: Save image, Report (PDF), Record, Export orbit

### 3 · Topology map

A topological map of the planned route. Geometry is abstracted to angles and
distances, so you read the branching plan rather than the lung shape.

<p align="center">
  <img src="desktop/screenshots/panel3.png" alt="BronchoRoute Topology map" width="80%">
</p>

- Auto-spin / reset rotation, drag to pan, Shift-drag to rotate, scroll to zoom
- Shared nodule list, route target and export controls

### 4 · Endoluminal

A first-person view from inside the airway, flying the planned route toward the
target.

<p align="center">
  <img src="desktop/screenshots/panel4a.png" alt="Endoluminal entry" width="60%">
  <img src="desktop/screenshots/panel4c.png" alt="Endoluminal mid route" width="60%">
  <img src="desktop/screenshots/panel4e.png" alt="Endoluminal at target" width="60%">
</p>

- `V` inside / outside / split · `R` back to start · `T` fly (Shift = faster)
- Live HUD: generation, lumen radius, remaining distance, turns ahead, flown
  route length, branch points, airway width

## Controls

| Panel | Input | Action |
|---|---|---|
| CT panes | `A` / `R` / `L` / `V` | Airway mask / route / lesion / target view |
| CT panes | Wheel or Shift-drag | Scroll slice or adjust window/level |
| Anatomical 3D | Drag / Shift-drag / wheel | Pan / orbit / zoom |
| Topology map | Auto-spin / reset rotation / drag / shift-drag rotate / scroll zoom | Move and explore the map |
| Endoluminal | `V` inside / outside / split · `R` back to start · `T` fly (Shift = faster) | Navigate the airway |

## What stays local

CT data, processed Cases, and exported reports stay on the Mac. The application
does not upload them.

## Licence

BronchoRoute is GPL-3.0-or-later. See [LICENSE](LICENSE), [COPYING.md](COPYING.md), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## More docs

- [desktop/README.md](desktop/README.md) — dev run, ffmpeg, weights, updates, signing and notarisation
- [GLOSSARY.md](GLOSSARY.md) — project vocabulary
- [desktop/README.md](desktop/README.md) — packaging and release notes
