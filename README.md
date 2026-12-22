# Crop Pulse — AI-Powered Crop Monitoring & Decision Support System

A web application that uses **Sentinel-2 satellite imagery** to monitor crop health, detect vegetation stress, and support agricultural decision-making. Built as a 30% progress demo for a Final Year Project.

---

## How It Works

### 1. User Registration & Farm Setup
Users register an account and add farms by drawing a polygon boundary on an interactive map or uploading a GeoJSON file. The system computes the farm area from the geometry (supports 1–1,000 hectares).

### 2. Satellite Data Acquisition
When analysis is triggered, the system queries the **Microsoft Planetary Computer STAC API** to find recent Sentinel-2 L2A scenes covering the farm boundary. It filters for low cloud cover (<20%) and selects the most recent scene. Only the pixels covering the farm area are downloaded (windowed reads), not the full 110km tile, keeping downloads fast (~12 seconds for 4 bands).

**Bands downloaded:**
| Band | Name | Resolution | Purpose |
|------|------|-----------|---------|
| B04 | Red | 10m | NDVI computation |
| B08 | NIR | 10m | NDVI & NDWI computation |
| B11 | SWIR | 20m (resampled to 10m) | NDWI computation |
| SCL | Scene Classification | 20m (resampled to 10m) | Cloud/shadow masking |

### 3. Geospatial Processing
- **Cloud masking** using the SCL band (excludes clouds, shadows, water, snow, defective pixels)
- **NDVI** = (B08 - B04) / (B08 + B04) — measures vegetation vigor
- **NDWI** = (B08 - B11) / (B08 + B11) — measures vegetation water content
- **Zone generation** — a 100m x 100m grid is intersected with the farm boundary; small slivers are merged into neighbors
- **Per-zone statistics** — mean, median, std, min, max for both NDVI and NDWI

### 4. Stress Detection
A rule-based classification system evaluates each zone:
- **Historical baseline** — z-score computed against the zone's prior observations (mean & std)
- **Within-field comparison** — relative deviation from the field-wide median
- **Severity levels:** NO_STRESS, LOW, MODERATE, HIGH, UNDETERMINED
- With fewer than 3 prior observations, baselines are marked INSUFFICIENT and only within-field comparison is used

### 5. Visualization
Results are displayed on an interactive Leaflet map with:
- Zones colored by stress severity (green → yellow → orange → red)
- Satellite imagery basemap
- Toggle between NDVI and NDWI stress views
- Click any zone for a popup with detailed statistics
- Full statistics table with all zones

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | FastAPI + Uvicorn |
| Database | SQLAlchemy ORM + SQLite |
| Auth | JWT (cookie-based) with bcrypt password hashing |
| Satellite Data | Microsoft Planetary Computer STAC API (Sentinel-2 L2A) |
| Geospatial | rasterio, numpy, shapely, geopandas, pyproj |
| Frontend | Jinja2 server-rendered templates + Leaflet.js + Leaflet Draw |
| Styling | Custom CSS with CSS variables |

---

## Project Structure

```
fyp/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI app setup, mounts static, includes routers
│   ├── config.py             # Pydantic Settings (thresholds, API URLs, JWT config)
│   ├── database.py           # SQLAlchemy engine + session
│   ├── models.py             # User, Farm, Zone, Acquisition, Observation, ZoneStat, StressResult
│   ├── auth.py               # JWT creation, password hashing, auth dependencies
│   ├── routers/
│   │   ├── auth.py           # Register, login, logout routes
│   │   ├── farms.py          # Add farm, farm detail, boundary validation
│   │   └── analysis.py       # Run analysis pipeline, view results
│   ├── services/
│   │   ├── satellite.py      # STAC search, windowed band download
│   │   ├── geospatial.py     # NDVI/NDWI, zone generation, zone stats
│   │   └── stress.py         # Rule-based stress detection
│   ├── templates/            # Jinja2 HTML templates
│   │   ├── base.html
│   │   ├── login.html
│   │   ├── register.html
│   │   ├── dashboard.html
│   │   ├── add_farm.html
│   │   ├── farm_detail.html
│   │   └── analysis_results.html
│   └── static/
│       └── style.css
├── data/                     # Created at runtime (gitignored)
│   ├── croppulse.db          # SQLite database
│   └── rasters/              # Downloaded satellite GeoTIFFs
├── demo_boundary.geojson     # Sample farm boundary near Multan, Pakistan
├── requirements.txt
├── run.py                    # Uvicorn entry point
└── .gitignore
```

---

## Clone & Run on Your Machine

### Prerequisites

- **Python 3.10+** installed
- **Git** installed
- Internet connection (for satellite data downloads from Microsoft Planetary Computer)

### Step 1: Clone the Repository

```bash
git clone https://github.com/Zaeem-Hassan/fyp.git
cd fyp
```

### Step 2: Create a Virtual Environment

```bash
# Windows
python -m venv venv
venv\Scripts\activate

# Linux / macOS
python3 -m venv venv
source venv/bin/activate
```

### Step 3: Install Dependencies

```bash
pip install -r requirements.txt
```

> **Note:** This installs ~80 packages including geospatial libraries (rasterio, geopandas, shapely). On some systems you may need GDAL installed separately. If `pip install rasterio` fails, try installing it via conda: `conda install -c conda-forge rasterio geopandas`.

### Step 4: Run the Application

```bash
python run.py
```

The server starts at **http://localhost:8000** with hot-reload enabled.

### Step 5: Use the App

1. Open **http://localhost:8000** in your browser
2. **Register** a new account (any username/email/password)
3. **Add a Farm:**
   - Enter a farm name, select a crop type, and set a planting date
   - Either **draw a polygon** on the map using the draw tool, or **upload** the included `demo_boundary.geojson` file (a ~200ha area near Multan, Punjab, Pakistan — good Sentinel-2 coverage)
4. **Run Analysis** — click the "Run Analysis" button on the farm detail page
   - The system searches for recent cloud-free Sentinel-2 imagery
   - Downloads the relevant bands (takes ~12 seconds)
   - Computes NDVI/NDWI indices and generates zones
   - Runs stress detection
5. **View Results** — an interactive map shows zones colored by stress severity, with a full statistics table below

---

## Configuration

Key settings in `app/config.py` (can be overridden via environment variables):

| Setting | Default | Description |
|---------|---------|-------------|
| `DEFAULT_SEARCH_DAYS` | 30 | How many days back to search for scenes |
| `MAX_CLOUD_COVER` | 20 | Maximum cloud cover percentage |
| `ZONE_CELL_SIZE_M` | 100 | Zone grid cell size in meters |
| `Z_SCORE_THRESHOLD` | -1.5 | Z-score below which a zone is flagged |
| `RELATIVE_DEVIATION_THRESHOLD` | -0.15 | Relative deviation threshold |
| `BASELINE_MIN_SAMPLES` | 3 | Minimum observations for baseline |

---

## Demo Boundary

The included `demo_boundary.geojson` is a rectangular polygon covering agricultural land near coordinates **(72.05E, 30.40N)** in Punjab, Pakistan. This area has reliable Sentinel-2 coverage and is good for testing.

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `pip install rasterio` fails | Install GDAL first, or use conda: `conda install -c conda-forge rasterio` |
| `bcrypt` version warning | Safe to ignore — passlib works with bcrypt 4.x and 5.x despite the warning |
| No scenes found | Try a larger `DEFAULT_SEARCH_DAYS` value or check if the boundary is in an area with Sentinel-2 coverage |
| Analysis takes too long | The windowed read downloads only the farm area; if still slow, check your internet connection |

## DevOps demo

Start with [local setup and CI](DEVOPS_GUIDE.md), [EC2 deployment](DEPLOYMENT_GUIDE.md) and [demo walkthrough](DEMO_GUIDE.md).
