# BronchoRoute • Mediastinal lymph nodes

The [standalone HTML demonstration](demos/BronchoRoute-Node-Lab.html) uses three synthetic targets and bypasses patient CT review. It cannot load CT examinations.

## What the red X means

The X is the intersection of a geometric ray with the segmented inner airway surface. It is an experimental spatial reference. **Do not use it to select a puncture site, needle angle or depth.** It does not predict where a needle will go. No vessel exclusion, safety corridor, scope mechanics, EBUS image registration, breathing compensation or real-time localisation is provided. An opaque or transparent rendering can hide intervening structures. Anatomy can change between inspiratory CT and bronchoscopy. The marker must never replace live ultrasound and Doppler assessment.

The algorithm finds a sampled point on the current route closest to a reviewed node's representative voxel (the in-mask voxel closest to its centroid). It casts a ray from that point towards the voxel. The X stays on the first wall hit. It can appear offset from the cyan mask because the virtual camera views the surface from another position. Moving the camera does not change the wall coordinates. Selecting a reviewed mask does not calculate a new route.

The app suppresses the X for missing or multiple separated intersections, missing local airway mask support, nearby interpolated or manual airway voxels, target overlap at the wall, some ambiguous route minima, endpoints, distant targets and occlusion. A 3 × 3 × 3 neighbourhood is checked. This does not establish CT accuracy or rule out a false branch. The 0.5 mm sampling interval, 2 mm endpoint margin, 35 mm search cut-off, 15 mm separation and 1 mm near-tie test are engineering heuristics. None is a clinical threshold. No X is a valid result.

## Source setup

Use a checkout of this branch that includes the module. Run these commands from the repository root. Download the standalone demo and open it locally in a WebGL 2 browser.

Use the existing BronchoRoute Python environment and build workflow for the server and desktop app. The local model path defaults to ~/.bronchoroute/agu.onnx and can be overridden with BR_LN_MODEL. Missing weights disable automatic segmentation only. Offline crosshair growth remains available.

For automatic inference, first review the model author's terms. The archive contains no third-party weights. The optional setup utility uses a separate Python 3.12 environment, downloads the original approximately 1 GB archive, verifies the published archive checksum and the AGUNet checkpoint SHA-256, and converts only that checkpoint to ONNX. It never loads patient data. Allow several GB of temporary disk space.

    python3.12 -m venv .ln-convert
    .ln-convert/bin/python -m pip install -r tools/requirements-ln.txt
    .ln-convert/bin/python tools/setup_ln.py

If Google Drive blocks the downloader, obtain models.zip from the original research project. The standalone converter accepts the unmodified ZIP. Choose a new output path if a model is already installed.

    mkdir -p ~/.bronchoroute
    .ln-convert/bin/python tools/convert_agu.py /absolute/path/models.zip ~/.bronchoroute/agu.onnx

## Review workflow

1. Open an approved de-identified contrast-enhanced CT case with existing lung lobes, CT airway mask, route and 3D assets. Use an editable local session. Open Mediastinal lymph nodes under Additional nodules.
2. Select Find candidates locally. Inspect components in all three CT planes. The network can miss nodes, merge nodes or include vessels. A negative result does not exclude lymph nodes.
3. Alternatively place the CT crosshair within a region and choose Grow from crosshair. The radius and HU tolerance limit a six-connected intensity flood. It can leak or clip the region and cannot classify tissue. Adjust the settings, correct individual voxels or clear the mask. Only one review mask is active at a time.
4. Compare the cyan mask with the original CT. Confirm review only when satisfied. Show wall reference opens the current endoluminal route and requests the geometric overlay. Check X on CT centres the crosshair at the nearest CT voxel when supported.
5. Return to Move crosshair after editing. Recheck after any route or segmentation change. Save review JSON before leaving the case. Session masks are not restored automatically. The JSON includes the case identifier, CT affine, x-fastest voxel indices, actions and geometric coordinates. Treat it as sensitive case data. It is a local research export, not an immutable audit log. The live X is intentionally omitted from clinical PDF and MP4 exports.

## Algorithm and testing

The optional local POST /api/cases/{case_id}/mediastinal uses the existing clinician and viewer guards. It takes the case CT and aligned lung lobe mask, resamples in RAS at 1 mm, crops to the lobe box, resizes to 128 × 128 × 144, clips to −250 through 500 HU and min–max normalises. CPU inference uses the first AGUNet output. Probabilities are resampled into the original BronchoRoute CT crop before thresholding at 0.5. Six-connected components are returned by voxel count. No malignancy classification or nodal station assignment is attempted.

The port uses BronchoRoute lobe masks and SciPy resizing. Equivalence to the authors' full TensorFlow pipeline remains unverified. No third-party model redistribution rights are assumed.

Run from the patched repository with its Python packages and Playwright Chromium installed.

    PYTHONPATH=. python tests/check_ln.py ~/.bronchoroute/agu.onnx
    python tests/check_ct.py

Tested in Linux with synthetic volumes, mock CT endpoints and Chromium. The original checkpoint converted and executed on CPU. The simple phantom yielded zero detected components. A separate deterministic test verified spatial placement of a known synthetic mask independently of model detection. Check CT-to-mesh registration, non-isotropic and oblique cases, handedness, lobar crop limits, projection occlusion and false positives against independently reviewed data before further research. Clinical performance, full desktop build, macOS memory, runtime, packaged dependencies, installer and standalone model download utility remain unverified. No patient data was used.

## Sources

- Bouget et al. Mediastinal lymph nodes segmentation using 3D convolutional neural network ensembles and anatomical priors guiding. [Paper](https://doi.org/10.1080/21681163.2022.2043778) and [original code, checkpoint location and terms](https://github.com/dbouget/ct_mediastinal_structures_segmentation).
- [Convex probe EBUS and colour Doppler](https://pmc.ncbi.nlm.nih.gov/articles/PMC9487380/).
