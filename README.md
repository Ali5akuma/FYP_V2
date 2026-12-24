# Crop Pulse — AI-Powered Crop Monitoring & Decision Support System

A web application that uses **Sentinel-2 satellite imagery** to monitor crop health, detect vegetation stress, and support agricultural decision-making. Built as a 30% progress demo for a Final Year Project.

---

## How It Works

### 1. User Registration & Farm Setup
Users register an account and add farms by drawing a polygon boundary on an interactive map or uploading a GeoJSON file. The system computes the farm area from the geometry (supports 1–1,000 hectares).

### 2. Satellite Data Acquisition
The system queries the **Microsoft Planetary Computer STAC API** for Sentinel-2 L2A scenes covering the farm boundary. It reads the small cloud layer first and uses a picture only if at least 70% of the field itself is clear (the cloud figure for the whole 110 km scene says little about one field). Only the pixels covering the farm area are downloaded (windowed reads), not the full 110km tile, keeping downloads fast (~12 seconds for 4 bands).

**Bands downloaded:**
| Band | Name | Resolution | Purpose |
|------|------|-----------|---------|
| B04 | Red | 10m | NDVI computation |
| B08 | NIR | 10m | NDVI & NDWI computation |
| B11 | SWIR | 20m (resampled to 10m) | NDWI computation |
| SCL | Scene Classification | 20m (resampled to 10m) | Cloud/shadow masking |

**Is it a field?** Before the analysis, the boundary is compared with two 10 m land-cover maps (ESA WorldCover and Impact Observatory/Esri, both CC BY 4.0). If both show little cropland, for example a lawn, buildings or water, the analysis is put on hold until the farmer redraws the boundary or confirms it really is a field. The maps show land type, not which crop is growing, and can miss new fields and orchards. Set `LAND_CHECK_ENABLED=false` to turn this off.

### 3. Geospatial Processing
- **Cloud masking** using the SCL band (excludes clouds, shadows, water, snow, defective pixels)
- **Reflectance offset** of 1000 is removed (ESA adds it since January 2022; without this NDVI is far too low)
- **NDVI** = (B08 - B04) / (B08 + B04) — measures vegetation vigor
- **NDWI** = (B08 - B11) / (B08 + B11) — measures vegetation water content
- **Zone generation** — a 100m x 100m grid is intersected with the farm boundary; small slivers are merged into neighbors
- **Per-zone statistics** — mean, median, std, min, max for both NDVI and NDWI

### 4. Stress Detection
A rule-based classification system evaluates each zone:
- **Historical baseline** — z-score computed against the zone's readings on earlier picture dates (mean & std). Pictures from before the planting date show the previous crop and are left out
- **Within-field comparison** — relative deviation from the field-wide median
- **Severity levels:** NO_STRESS, LOW, MODERATE, HIGH, UNDETERMINED
- With fewer than 3 prior observations, baselines are marked INSUFFICIENT and only within-field comparison is used

### 5. Visualization
Results are displayed on an interactive Leaflet map with:
- A plain-language result for the farmer: overall crop health, what to do next, and numbered spots to check with their position in the field
- Zones colored by the worse of the NDVI and NDWI stress levels (green → yellow → orange → red) on satellite imagery
- **Map options** (closed by default): NDVI or NDWI only, street map, 3D view, color strength
- **Full details** (closed by default): averages, possible reasons, scene information, per-zone statistics and CSV export

### 6. Field Weather
Each farm page shows where the field is (province, city or district, nearest known place and coordinates, all worked out from the drawn boundary) and the weather there: conditions now, the past 7 days and a 7-day forecast, with a temperature and rainfall chart and a short rule-based farming note.

The panel opens with a live picture of the sky: the sun by day or the moon by night, at its real place on its path, with the part of the day, sunrise, sunset, moonrise, moonset and moon phase. These are calculated from the field's position (`app/services/sky.py`, right to a minute or two on flat land) and need no extra service. A humidity section shows the next 24 hours, the dew point, and a warning when long damp spells could help fungal disease.
- Data comes from [Open-Meteo](https://open-meteo.com/) (no API key). Its free service is for **non-commercial use only**, and its CC BY 4.0 licence requires the credit link shown on the panel.
- Past days are weather-model estimates, not station readings.
- The server sends only the field's approximate location (rounded to about 100 m), and caches replies for 30 minutes.
- Place names come from [OpenStreetMap](https://www.openstreetmap.org/copyright) through its public Nominatim service (one request per second at most, credit link required). Each field is looked up once and saved in the database. Set `GEOCODER_USER_AGENT` to identify your deployment.

### 7. Automatic Checks and Alerts
A background thread inside the app does this on the server, with no page open (`app/services/scheduler.py`):
- **Backfill:** when a field is saved, all usable pictures of the past 90 days are analysed, oldest first. Fields saved before this feature are backfilled once too, and their old results are replaced by corrected ones.
- **Daily check** at 03:00 UTC (08:00 in Pakistan): looks for new picture dates and analyses only those. A check missed while the server was off runs when it is back.
- **No duplicates:** the `field_images` table has a unique key on field and picture date. Skipped pictures are kept there with the reason, shown under "Past health checks".
- **Failures** are logged and retried after 1, 6 and 24 hours, then given up. Work cut off by a restart is picked up again.
- **E-mail alerts** go out when moderate or high stress newly covers 20% of the field, or grows by 20 more points. Two pictures in a row must show it, because haze can spoil one. It counts as new again after falling below 10%. A backfill never sends e-mail, and ripening or harvest can still look like stress.
- Run exactly **one** app process: the thread and its lock live inside it.

To send e-mail set `SMTP_USER` and `SMTP_PASSWORD` (for Gmail, an [app password](https://myaccount.google.com/apppasswords)). Without them alerts are recorded, and dropped after 3 days.

### 8. Place Search
The Add Field page finds villages, towns, cities and districts in Pakistan by name, in English or Urdu, and copes with small spelling mistakes. It uses [Photon](https://photon.komoot.io/), a free search service built on OpenStreetMap, through the app's own server. Villages missing from OpenStreetMap can be reached by pasting a position such as `32.3355, 72.8392`. The public Photon service is for fair, light use; set `PLACE_SEARCH_URL` to your own copy for heavy traffic.

### 9. Settings
Each user has a Settings page with an overview, and can change:
- **Account:** full name (the username used to sign in stays), e-mail (needs the current password) and password (signs out every other device).
- **Units:** hectares, acres, or kanal and marla (1 marla = 272.25 sq ft, 20 marla = 1 kanal, 8 kanal = 1 acre); °C or °F. 12-hour or 24-hour times. The database and the CSV export always use hectares.
- **Stress alerts:** on or off, and how early: from 10%, 20% or 40% of the field. These scale the `ALERT_*` limits below.
- **Defaults:** map background, province and usual crop.
- **Fields:** rename, or delete for good with all results.

These are kept in the `user_settings` table (`app/routers/settings.py`), which is created on start.

### 10. Health Over Time, Comparing Dates and Reports
- **Chart:** a field with two or more analysed pictures shows greenness (NDVI), leaf moisture (NDWI) and weak area by picture date. Averages are weighted by zone size. Pictures from before planting are shaded and not joined to the current crop.
- **Compare two dates:** both maps, a map of the change and a table, with the largest drop first. Changes up to 0.05 count as "about the same".
- **Report:** one page for a result, saved as PDF through the browser's print window. "Share on WhatsApp" opens WhatsApp with a short text; nothing is sent until the user presses send.

### 11. Field Visits (Accuracy)
Under a result from the last 10 days, the farmer can report what a spot really looked like. The Field Visits page then shows how often the app agreed, with a match table, precision, recall and the 95% Wilson interval, and exports the visits as CSV. "Weak" means moderate or high stress. The figures are only as good as the visits: include healthy-looking spots, and aim for at least 30.

### 12. Sign-in Safety and Phone App
- Five wrong passwords for an account from one address, or 30 from everywhere, block sign-in for up to 15 minutes. The counts are in memory, so a restart clears them.
- **Forgot password** e-mails a link that works once, for 30 minutes. It needs the `SMTP_*` settings and `PUBLIC_URL`; without them the page says so.
- On an HTTPS address the site can be installed on a phone from the browser menu ("Add to Home screen"). It still needs the internet: field data is never stored on the phone.

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | FastAPI + Uvicorn |
| Database | SQLAlchemy ORM + SQLite |
| Auth | JWT (cookie-based) with bcrypt password hashing |
| Satellite Data | Microsoft Planetary Computer STAC API (Sentinel-2 L2A) |
| Weather Data | Open-Meteo Forecast API |
| Place Names | OpenStreetMap Nominatim |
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
│   │   ├── auth.py           # Register, login, logout, password reset
│   │   ├── insights.py       # Compare dates, report, field visits
│   │   ├── settings.py       # Settings page
│   │   ├── farms.py          # Add farm, farm detail, field weather, boundary validation
│   │   └── analysis.py       # Run analysis pipeline, view results
│   ├── services/
│   │   ├── pipeline.py       # Analyses one picture; shared by the button and automatic checks
│   │   ├── scheduler.py      # Backfill and daily check
│   │   ├── alerts.py         # Stress and password e-mails
│   │   ├── history.py        # Health over time, comparing dates, accuracy
│   │   ├── attempts.py       # Limits wrong passwords
│   │   ├── satellite.py      # STAC search, windowed band reads
│   │   ├── geospatial.py     # NDVI/NDWI, zone generation, zone stats
│   │   ├── stress.py         # Rule-based stress detection
│   │   ├── land_check.py     # Is the boundary farmland?
│   │   ├── weather.py        # Open-Meteo weather, farming notes
│   │   └── place.py          # Province, district and nearest place from the boundary
│   ├── templates/            # Jinja2 HTML templates
│   │   ├── base.html
│   │   ├── login.html
│   │   ├── register.html
│   │   ├── dashboard.html
│   │   ├── add_farm.html
│   │   ├── farm_detail.html
│   │   └── analysis_results.html
│   └── static/
│       ├── style.css
│       ├── weather.css       # Field weather panel
│       └── weather.js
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
   - Either press **Draw field** under the map and tap the corners (there is a **Full screen** button), or **upload** the included `demo_boundary.geojson` file (a ~200ha area near Multan, Punjab, Pakistan — good Sentinel-2 coverage)
4. **Run Analysis** — click the "Check crop health" button on the farm detail page
   - The system searches for recent cloud-free Sentinel-2 imagery
   - Downloads the relevant bands (takes ~12 seconds)
   - Computes NDVI/NDWI indices and generates zones
   - Runs stress detection
5. **View Results** — the page shows the overall crop health, a map with numbered spots to check, and what to do; open **Full details** for the statistics table

---

## Configuration

Key settings in `app/config.py` (can be overridden via environment variables):

| Setting | Default | Description |
|---------|---------|-------------|
| `DEFAULT_SEARCH_DAYS` | 30 | How many days back the "Check crop health" button looks |
| `MIN_CLEAR_RATIO` | 0.70 | Share of the field that must be free of cloud |
| `AUTO_ANALYSIS_ENABLED` | true | Backfill, daily check and alert e-mails |
| `BACKFILL_DAYS` | 90 | How far back a new field is analysed |
| `DAILY_CHECK_HOUR_UTC` | 3 | Hour of the daily check |
| `ALERT_START_SHARE` / `ALERT_WORSE_BY` / `ALERT_CLEAR_SHARE` | 0.20 / 0.20 / 0.10 | Alert limits, as shares of the field |
| `ALERT_CONFIRM_PICTURES` | 2 | Pictures in a row that must show the stress (1 = sooner, more false alarms) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Gmail, 587 | E-mail account for alerts and password links |
| `PUBLIC_URL` | empty | Site address for the links in e-mails |
| `ZONE_CELL_SIZE_M` | 100 | Zone grid cell size in meters |
| `Z_SCORE_THRESHOLD` | -1.5 | Z-score below which a zone is flagged |
| `RELATIVE_DEVIATION_THRESHOLD` | -0.15 | Relative deviation threshold |
| `MIN_BASELINE_SAMPLES` | 3 | Minimum observations for baseline |

---

## Languages

The app is available in English and Urdu. The button at the bottom of the menu, on the sign-in pages and under
Settings switches the language. The choice is kept in the account and also applies to its e-mails.

- The code is written in English. `app/static/lang-ur.js` holds the Urdu text for each English text, for the server
  (`app/i18n.py`) and the browser (`app/static/i18n.js`). To correct a wording, change the right-hand side of its line.
- Keep places such as `{n}` or `{field}` in the Urdu text. A text without a translation is shown in English.
- In templates write `{{ _('Text') }}`, in scripts `t('Text')`. `tests/test_language.py` fails if a text has no Urdu.
- Names of fields, villages and cities are not translated. The spreadsheet downloads stay in English.
- The Urdu was not yet reviewed by a farming expert. Please have a fluent speaker read it before farmers use it.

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
