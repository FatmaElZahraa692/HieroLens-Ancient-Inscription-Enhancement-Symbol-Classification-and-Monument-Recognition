# HieroLens 𓂀

An image-processing project for recognizing Egyptian hieroglyphic symbols and building an interactive 3D relief model of the carving.
Built by **Taqwa** and **Fatima Alzahraa**.

---

## 1) Project Structure

```text
HieroLens/
├── backend/                  <- Backend (Flask + OpenCV)
│   ├── app.py                <- Server entry point (this is the file we run)
│   ├── fatima/               <- Fatima's code: preprocessing, segmentation, shape features, matching, relief
│   │   └── hierolens_fatma.py
│   └── taqwa/                <- Taqwa's code: descriptors, fused recognition, Shape from Shading, STL
│       └── hierolens_taqwa.py
├── frontend/                 <- Frontend (HTML + CSS + JS)
│   ├── index.html
│   └── static/               <- CSS, JavaScript, fonts, Three.js (all local, no internet required)
├── Dataset/                  <- train and test (symbol images)
├── outputs/                  <- Generated OBJ/STL files (created automatically)
├── requirements.txt
└── README.md
```

The frontend and backend work together: the server serves the page and receives uploaded images. **Do not open `index.html` by double-clicking it** — you must start the server first.

---

## 2) Step-by-Step Setup (PyCharm on Windows)

### Step 1: Extract the Archive
Extract `HieroLens.zip` to a fixed location, such as `C:\Projects\HieroLens`. Inside it, you should see the `backend`, `frontend`, and `Dataset` folders.

### Step 2: Open the Project in PyCharm
`File → Open`, then select the **HieroLens** folder itself (the one containing `backend` and `frontend`) and click OK.

### Step 3: Create the Virtual Environment
`File → Settings → Project: HieroLens → Python Interpreter → Add Interpreter → Add Local Interpreter → Virtualenv Environment → New`
Choose Python 3.10 or newer, set the location to `HieroLens\.venv`, then click OK.

### Step 4: Install Dependencies
Open the **Terminal** at the bottom of PyCharm (make sure you see `(.venv)` at the start of the line) and run:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks environment activation, switch the Terminal type to `cmd` or run `.venv\Scripts\activate.bat` first.

### Step 5: Run the Application
In the same Terminal:

```bash
python backend/app.py
```

You should see the message: `HieroLens is starting... open http://127.0.0.1:5000`
(Or right-click `backend/app.py` and choose **Run 'app'**.)

### Step 6: Open the Web Interface
Open your browser and go to: **http://127.0.0.1:5000**
At the top right, you will see a status dot turn to "Symbol library ready" (the first run takes a few seconds to load the library).

### Step 7: Stop the Application
Return to the Terminal and press `Ctrl + C`.

**Mac / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python backend/app.py
```

---

## 3) How to Use the Interface

### A) Testing Symbol Recognition & 3D Relief
1. Open the interface, and in the hero slab or left column click any thumbnail under "No photo at hand" (these are real test images from `Dataset/test`), or click **Try a test symbol now**.
   - You can also upload your own image: drag and drop it or click the dashed box. Try any file from `Dataset/test` or a full carved inscription photo.
2. Click **Analyze**.
3. The results will appear across four tabs:
   - **Result**: Your symbol next to the closest match in the library, the match score, top candidates, a live auto-rotating **3D relief model**, and an interactive before/after comparison slider. If the image is from the test samples, it will show "Expected … Correct/Different".
   - **Symbols**: Every detected symbol along with its match score and geometric shape analysis (contour, convex hull, polygon, skeleton).
   - **Outlines**: Edges using Canny, Sobel, and Laplacian methods (individually or side-by-side).
   - **3D relief**: Full interactive 3D studio with auto-rotation modes, stone finishes, lighting controls, PNG snapshot, and OBJ/STL export.

**Important notes to mention transparently:**
- The "Match score" represents shape similarity, not a probability.
- The library includes the **30 most frequent symbols** from the dataset. Less frequent symbols will not be recognized accurately.
- In testing on `Dataset/test` images (across the 30 classes), the top-1 match is correct in about **86%** of cases, and within the top 3 candidates in about **97%** of cases (using the default Template matching method). When the library used only 3 images per symbol as in the older version, accuracy was around 40%.
- The 3D model is estimated from a single image, so it provides relative depth rather than true metric measurements.

### B) Language
The **العربية / English** button in the top-right switches the entire interface.

---

## 4) Pushing the Project to GitHub from PyCharm

First time, in the Terminal inside the project folder:

```bash
git init
git add .
git commit -m "HieroLens: backend + frontend"
git branch -M main
git remote add origin https://github.com/<your-username>/HieroLens.git
git push -u origin main
```

(Create an empty repository named `HieroLens` on GitHub first, without a README.) The `.gitignore` file is already configured and ignores `.venv`, `outputs`, and `__pycache__`. The `Dataset` folder is around 17 MB, which is well within GitHub's limits.

Afterward, for any updates: `git add .`, then `git commit -m "description"`, then `git push`.

---

## 5) Evaluation Tools (Optional, for the Report)

From the `backend` folder:

```bash
cd backend
python -m taqwa.hierolens_taqwa eval --dataset ../Dataset/train --n 300 --out ../out/eval
```
This prints the accuracy of each method and generates confusion matrices. You can also run Fatma's code standalone:
```bash
python -m fatima.hierolens_fatma ../Dataset/test/070000_M17.png --save
```

## 6) Troubleshooting

| Problem | Solution |
|---|---|
| `ModuleNotFoundError: cv2` / `flask` | Make sure PyCharm's Python interpreter is set to `.venv` and re-run `pip install -r requirements.txt` |
| Page does not open | Make sure `python backend/app.py` is still running, and port 5000 is not in use |
| "Dataset/train not found" error | The `Dataset` folder must sit alongside `backend` and `frontend` (not nested inside an extra folder) |
| 3D model is blank | Your browser must support WebGL (Chrome, Edge, or Firefox) |
| First analysis is slow | Normal — it loads the symbol library once (loaded in the background as soon as the server starts) |
