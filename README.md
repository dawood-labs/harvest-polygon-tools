# harvest-polygon-tools

Three small Python tools for harvest monitoring.
Tools 1 and 2 turn a classified raster into polygons of **remaining cane (81)** and **harvested (82)**.
Tool 3 turns one harvest report into an Excel workbook of statistics per boundary unit.

## What the two tools do

```
classified raster + field layer (L1)
              |
              v
   Tool 1: preprocess_classified.py
   (remaining-cane polygons, class 81)
              |
              v
   Check and edit in QGIS (by hand)
              |
              v
   Tool 2: postprocess_remaining.py
              |
              v
   Remaining cane 81  +  Harvested 82
```

- **Tool 1** reads a classified raster (1 = cane) and the field layer L1.
  It makes cane polygons with their area (acres by default; hectares, rai, square metres or square kilometres on request).
- You check these polygons in QGIS and fix them by hand if needed.
- **Tool 2** takes your checked layer and L1. It writes the final layer with class 81 and class 82.
  It also checks that 81 + 82 equals the area of L1.

L1 means the area that had cane before this report.

Reports are cumulative: report 1 first, then report 2, 3 ... on the same L1.
From report 2 on, give Tool 2 the result of the previous report (`--previous`, or question 7).
Then area that was harvested (82) in the previous report never comes back as remaining cane (81).

## Why they exist

Analysts used two ArcMap Model Builder models for every report.
Together they had 41 tool boxes (13 + 28) that someone set up and ran by hand.
These tools do the same work with one command each. They are faster and give the same result on every machine.

## Install

1. Python 3.10 or newer.
2. One command:

```
pip install numpy rasterio shapely pyogrio pyproj openpyxl
```

or `pip install -r requirements.txt`. Shapely must be 2.0 or newer.

3. Optional: `pip install psutil`. The tools then read free memory more exactly.
4. Download the `.py` files into the **same folder**.
   Tools 2 and 3 import Tool 1 from their own folder.

Test the install. You must see a version number and no error:

```
python -c "import numpy, rasterio, shapely, pyogrio, pyproj, openpyxl; print(shapely.__version__)"
```

## Quick start

### Question mode (easiest)

Run a tool with no arguments. It asks its questions. Enter keeps the value in [brackets].

```
python preprocess_classified.py
```

Tool 1 asks, for example:

```
1) Classified raster (.tif):
2) L1 layer (.shp / .gpkg / .geojson):
3) Output folder [...]:
   Save as:  1) Shapefile (.shp)   2) GeoPackage (.gpkg)   3) GeoJSON (.geojson)  [1]:
4) Apply the majority filter? [Y/n]:
5) Projection used to calculate areas (detected from the data extent):
6) Unit for areas:
   1) Acres            2) Hectares         3) Rai (Thailand)
   4) Square metres    5) Square kilometres
   Choose a number or type the name [1]:
7) Remove slivers? [Y/n]:
   Minimum area in acres [0.2]:
Start? [Y = start, e = edit the answers, c = cancel]:
```

The unit answer can be the number, the name or a short form (`ha`, `rai`, `m2`, `sq km`).
A spelling mistake is confirmed first: `Did you mean Hectares? [Y/n]:`.
In another unit the default sliver size stays the same size as 0.2 acres: `Minimum area in rai [0.506 = 0.2 acres]:`.

Read the summary (`Your answers:`) before you press Enter at `Start?`. Something wrong: type `e`, the
questions come again with your answers in `[ ]`; Enter keeps an answer, typing replaces it.
Then check the result in QGIS, save your edited layer, and run Tool 2:

```
python postprocess_remaining.py
```

Tool 2 asks, for example:

```
1) Checked remaining-cane layer (FINAL, .shp / .gpkg / .geojson):
2) L1 layer (.shp / .gpkg / .geojson):
3) Output folder [...]:
4) Projection used to calculate areas (detected from the data extent):
5) Unit for areas:
6) Turn small harvested pieces that touch remaining cane into remaining cane? [Y/n]:
   Largest piece size in acres (pieces <= this size change) [0.2]:
7) Previous report: its harvested (82) area stays harvested in this report.
   Previous report result (.shp / .gpkg / .geojson, or none) [none]:
Start? [Y = start, e = edit the answers, c = cancel]:
```

Question 7: for the first report type `none` (or press Enter when `[none]` is shown).
From the second report on, give the result file of the previous report. When you start a new report, Enter offers
the result of your last run and says so (`Enter = ... (the result of your last run)`); check it is the report before.

Tool 2 always writes both classes in question mode (`--classes 81` or `82` exists in flag mode).
Use the same L1, the same UTM zone and the same unit in both tools.

### Flag mode (no questions)

```
python preprocess_classified.py --raster classified.tif --l1 L1.shp --out remaining_cane.shp --min-acres 0.2 --utm 47N --neighbors 4
python postprocess_remaining.py --final checked.shp --l1 L1.shp --out final.shp --sliver-acres 0.2 --utm 47N
python postprocess_remaining.py --final checked.gpkg --l1 L1.gpkg --l1-layer fields --out final.geojson --unit hectares --utm 47N
python postprocess_remaining.py --final checked_2.shp --l1 L1.shp --out final_2.shp --utm 47N --previous final_1.shp
```

The last line is report 2: `--previous` is the result of report 1.

`--min-acres` / `--sliver-acres` are always in acres (old scripts keep working).
`--min-area` / `--sliver-area` are in the unit of `--unit`; giving both forms is an error.
Exit codes: 0 = done, 2 = a wrong flag or file, 3 = the file was written but the geometry check found a problem.

Run `python <tool>.py --help` to see every flag.

## Inputs and outputs

| Tool | Input | Output |
|---|---|---|
| Tool 1 | classified raster (cane value 1 by default, change with `--cane-value`), L1 layer (.shp, .gpkg, .geojson or .json) | cane polygons, class 81 |
| Tool 2 | your checked remaining-cane layer, the same L1 (same formats) | polygons of class 81 and 82 |

- Output fields: `predicted` (class code) and ONE area field in the chosen unit:

| Unit | Field | Decimals | Size |
|---|---|---|---|
| acres (default) | `area_ac` | 3 | 4,046.85642 m2 |
| hectares | `area_ha` | 3 | 10,000 m2 |
| rai | `area_rai` | 3 | 1,600 m2 |
| square metres | `area_m2` | 1 | 1 m2 |
| square kilometres | `area_km2` | 6 | 1,000,000 m2 |

- With the default unit the files are byte for byte the same as before units existed.
- Output coordinate system: EPSG:4326 (WGS 84).
- Class codes: `81` = Remaining cane, `82` = Harvested.
- Output format: shapefile (.shp), GeoPackage (.gpkg) or GeoJSON (.geojson / .json). A shapefile cannot be bigger than 2 GB, so use .gpkg for very big results. GeoJSON is about 2.5 times larger than a shapefile; it follows RFC 7946 (no crs member = WGS 84, outer rings counter-clockwise) and keeps every coordinate exactly (no rounding).
- A GeoPackage with several layers: the tools use its only polygon layer; otherwise question mode lists the layers and asks, and flag mode needs `--l1-layer NAME` / `--final-layer NAME`. A GeoJSON file without a crs member is WGS 84.
- The RESULT block shows a `% of area` column (Tool 1: share of the cane inside L1; Tool 2: share of 81 + 82, and the changed small pieces as a share of L1).
- Tool 2 prints an area check. `OK` means 81 + 82 equals the area of L1.

### Previous report (report 2, 3 ...)

Why: Tool 2 turns small harvested pieces (0.2 acres or smaller) that touch remaining cane into remaining cane.
In report 2 such a piece can be area that was already harvested in report 1.
Without the previous report it would come back as remaining cane, and the statistics would show a negative harvest.

What `--previous` does, step by step:

1. It reads the previous report's result and keeps the polygons with `predicted` = 82 (harvested).
   Other classes (81, cloud, no data) are not used. A file in another coordinate system is reprojected;
   broken shapes are repaired (a NOTE line says how many).
2. After the sliver rule, every remaining (81) polygon is cut by those harvested polygons.
   The shared area becomes 82. The new 82 pieces are merged with the 82 polygons they touch.
3. Only area inside this L1 can change. Harvested polygons of the previous report outside this L1 are not used.
4. 81 + 82 still equals L1. The two layers never match to the millimetre (other vertices, a projection
   round trip), so a part narrower than 1 cm on average is not moved: no slivers are made.

The RESULT block gets a section `Previous report (its harvested area stays harvested)`, for example:

```
Previous report (its harvested area stays harvested)
  Harvested before, on this L1                    9,850   12,407.315
  Remaining in this run, made harvested             512      120.350  (0.1 % of L1)
```

The first row is the previous report's harvested area that lies on this L1 (a row `outside this L1 (not used)`
appears when some lies outside). The second row is the area that came out as remaining cane in this run but was
harvested before; it is 82 now.

A wrong 82 in the previous report is carried forward into every later report: correct it in the previous report's
file first, then run Tool 2 again.
`Settings used` shows the previous file (`Previous    : none (first report)` for report 1).

Clear errors stop the run: the previous file has no `predicted` field, it is the output of this run (choose
another output name: the previous report must stay as it is), it is the FINAL or L1 file, or it covers another place.
A WARNING says when no harvested polygon of the previous report lies on this L1 (wrong area?).

### Geometry guarantee

Every output feature is one valid 2D Polygon: no MultiPolygons, lines, points, null or empty shapes, no self-intersections (GEOS rules), no repeated vertices and no overlapping polygons.
Just before writing, a quality gate repairs or drops what breaks these rules (same class overlaps are merged, between 81 and 82 the 81 wins).
After writing, the tool reads the saved file again and prints a `Geometry check` section; every row must say `OK`.
Dirty inputs are accepted: only their polygon parts are used, and a NOTE line says what was repaired or ignored, for example `NOTE: L1: 595 invalid polygons repaired.`

## What happens when you run it again

The tool finds the earlier run and asks: `Continue the last run with these settings? [Y/n]:`

The memory of the last run is kept in the folder of the script (in a hidden sub-folder `.harvest_tools`), not on
the computer. One folder per area, with its own copy of the two scripts, means its own memory: a copy never
shows or reuses the run of another folder. The first line of the screen says which folder is speaking.
If that folder cannot be written (a read-only share), the old place in your home folder is used and a NOTE says so.
The saved copy of the prepared L1 stays in your home folder and is shared by all folders.

- **Continue** after a stop, a power cut or Ctrl+C: press Enter. Finished tiles are reused.
- **Change one late setting** (sliver size, projection, unit, output format): answer `n`, change that one value.
  Only the last step runs again, in seconds.
- **Add or change the previous report** (Tool 2): only that step and the writing run again.
- **New output name**: answer `n` and type the new name. The saved work of the earlier run is reused
  (`Reusing saved work from ...`).
- **Changed the filter** (Tool 1): the tiles must be computed again. The tool asks before it does.
- **Changed an input file**: the tool sees it and recomputes what it must.
- **Start fresh**: delete the `<output name>_work` folder, then run.

## How it works

- The raster is cut into tiles. Each tile is done on its own and saved (a checkpoint), so a stopped run continues.
- The tool reads your cores and free memory first.
  It plans how many processes and threads to use (processes x threads = tiles at the same time) and the tile size.
- Tool 2 cuts the L1 polygons into chunks in the same way.
- Area is calculated in one UTM zone that you choose (the tool suggests one). Use the same zone for every report.
- The result is the same on every machine and for every tile layout. A brute-force test checks this.
- The tool writes the output under a temporary name and swaps it in at the end.

## Verified results

Test area: a sugarcane area in Kenya. Raster 6,775 x 6,835 cells at 10 m. Field layer: 44,921 polygons, 40,345 acres.

- Tool 1 gives 28,246 polygons, the same as the existing step-by-step script. Exactly 1 polygon differs, by 0.007 acre.
  The cause is a raster-edge rule of the majority filter.
- Tool 2, run on a real final file of the old workflow, reproduces it: 36,088.453 vs 36,088.452 acres. Shapes are equal to about 0.01 acre.
- Remaining + harvested equals the L1 area (40,345.122 acres).
- Speed: the step-by-step script took 192.6 s. Tool 1 takes about 6 s on a 16-core server and 13.8 s on a 12-core laptop with under 3 GB of free memory.
  Tool 2 takes 31.4 s on that laptop (about 15 s on the server).
- 100 automated tests.

## Known limits

- The 8-neighbour majority filter and the raster-edge rule follow the Esri documentation.
  They were not compared with an ArcMap output.
- With very little free memory (under about 2 GB) the tools can use somewhat more than planned.
- The tools were checked on one test area.

## Tool 3: harvest_stats_excel.py (statistics workbook)

It reads ONE harvest report (polygons with a class field: 81 remaining, 82 harvested, maybe other codes)
and a boundary layer. It writes an Excel workbook with the areas per boundary unit.
For the next report you give it the workbook of the report before. It carries the history forward
and never computes old reports again. Six reports in a season give six workbooks; each holds
everything up to its date.

```
python harvest_stats_excel.py
```

Questions (Enter keeps the value in [brackets]):

```
1) Boundary layer (.shp / .gpkg / .geojson):
   Fields of units.shp:
   1) name (26 values, e.g. A, B)
   2) name_2 (8 values, e.g. C, D)
2) How many levels do you want statistics for? [1]:
   Field for level 1 (the largest areas):
   Column title for this level [name_2]:
   Field for level 2 (inside level 1):
   Column title for this level [name]:
3) Harvest report layer of this date (.shp / .gpkg / .geojson):
   Class field: predicted
4) Report date (YYYY-MM-DD or DD-MM-YYYY) [2026-01-12]:
5) Workbook of the previous report (Enter = this is the first report):
5b) Field survey layer for a field-wise sheet (Enter = none):
6) Projection used to calculate areas (detected from the data extent):
   Unit for areas:
7) Output folder [...]:
   Output name (saved as .xlsx) [report_stats]:
8) Language of the workbook: 1) English   2) Thai   3) Both (two workbooks, English and Thai)
Start? [Y = start, e = edit the answers, c = cancel]:
```

- A level is a column whose values make the rows, e.g. province, then district (most workbooks have 1 to 4; more
  than 6 is asked again). Levels are the fields you choose, largest unit first. Each distinct combination of their
  values is one row.
  The field name is used in headers, sheet names and charts; a column title replaces it (Enter keeps the name).
- The class field is `predicted`; without it the tool lists the fields and asks.
- The date comes from the file name (YYYY-MM-DD) when it has one.
- With a previous workbook, the level fields, the unit and the projection must be the same as in it.

**One file per level.** Often each level is its own file (for example a region file with 1 polygon, a province
file with 7, a district file with 57, a subdistrict file with 326; each with one name field). Give them all at
question 1 (separated by `;`, or drag them into the window), or give the folder that holds them. There is no need
to join them in a GIS first. The tool works out the rest and shows one summary:

```
1) Boundary layer (.shp / .gpkg / .geojson; several files, one per level, or a folder also work): D:\data\levels
   Levels found: Region (1 polygon) > Province (7) > District (57) > Subdistrict (326)
   Files used: region.shp (field Region); province.shp (field Province); district.shp (field District); ...
   Skipped: report_2026-01-12.shp (the harvest report); roads.shp (no polygons)
   Every unit lies inside one bigger unit.
   Is this right? [Y = yes, e = change]:
```

- Order: the file with the fewest polygons is the largest level, the one with the most polygons the smallest.
  When two files have as many polygons, the one that contains the other comes first.
- Name field: taken without asking when it is clear (the only field; or the field named like a word of the file
  name, e.g. field `Province` in `..._Province_....shp`; or the only text field whose values all differ). Otherwise
  the tool asks once for that file (flag mode: give `--levels`).
- Column titles: the field names. When every file uses the same field name (e.g. `name`), the part of the file
  names that differs is used (`area_Region.shp`, `area_District.shp` -> `Region`, `District`).
- Join, nested levels (every small unit lies in one bigger unit): the smallest units keep their polygons exactly and
  each one gets the name of the bigger unit that holds most of its area.
- Join, crossing levels (small units cut by the line of a bigger level, e.g. UCs that lie in several villages): the
  units are cut into the pieces of all levels; one row per piece, named by every level that holds it, so every name
  of every level appears and each unit's total is exact. Thin edge slivers (boundary lines that do not match) are
  joined to a bigger piece of the same smallest unit. Land inside a bigger level but in no smaller unit gets its own
  row with `(no value)` for the missing levels; only crop outside every level is `(outside the boundary)`. Files that do not cover the same place, or where more than 10 % of the small
  units lie outside a bigger level, are refused.
- A folder: only its vector files are read (not sub-folders). Skipped, with the reason: the report, a layer whose
  class field holds 81 / 82, layers without polygons, files that are not vector layers, and the joined file of an
  earlier run.
- One file with the levels stacked under each other (each polygon has a value in only one level field) is split
  into its levels and joined the same way (NOTE).
- `e` at the summary lets you change the order (or leave a file out), the field of a file and the titles.
- The joined layer is saved next to the workbook as `<output name>_boundary_levels.gpkg` (one field per level, the
  polygons of the smallest level, their own coordinate system). The next report uses it without questions.

Flag mode:

```
python harvest_stats_excel.py --boundary units.shp --levels name_2,name --level-titles "Area,Unit" --report report_2026-01-12.shp --previous report_2025-12-23_stats.xlsx --out report_2026-01-12_stats.xlsx
```

One file per level, or a folder (`--levels` is optional here: left out = found automatically; given = one field
per file, matched to the files by name, else in the order of the files, and that order is the level order):

```
python harvest_stats_excel.py --boundary region.shp province.shp district.shp subdistrict.shp --report report_2026-01-12.shp --unit rai
python harvest_stats_excel.py --boundary D:\data\levels --report report_2026-01-12.shp --level-titles "Region,Province,District,Subdistrict"
```

Other flags: `--date`, `--class-field`, `--class-names 282=Cloud`, `--unit`, `--utm`, `--no-pivot`, `--boundary-layer`
(one boundary file only), `--report-layer`, `--fields`, `--fields-layer`, `--field-id`, `--field-columns` (see
"Field-wise sheet"), `--language en|th|both`, `--decimals N` (see "Language, formulas and decimals").

Memory: before reading the report the tool looks at the free memory of the machine (minus the same buffer as the
other tools: 20 % of it, between 0.5 and 1 GB). A report that fits is read at once; a larger one is read in parts and
the areas are added up (same numbers, one NOTE line says so). Work runs on all cores (`--workers` to limit).

Other data: the class may be stored as a number or as text (`82`, `82.0`, `'82'`); a report in another code table
is read with `--harvested-code` (and `--remaining-code`), asked in question mode when the report has no class 82 and
kept for the season. Dates in file names are read as `2026-01-15`, `15-01-2026` or `20260115`. Exact copies of a
polygon are counted once; overlapping report polygons, inputs that do not cover the same place, coordinates that
are not degrees and two inputs given as layers of one file are reported or refused with a clear message.

In question mode the second and later reports of a season need only the new report: the script folder remembers
the last workbook, and boundary, levels, projection and unit are taken from it. A class other than 81 and 82 can
be given a name (Enter keeps the code); the name is used in the column headers and carried to later reports.

### Field-wise sheet (optional)

Give the field survey layer and the workbook gets one more sheet, `Field data`: one row per field, so the reader
can match every field with their own database through the original field id.

- Question mode: question `5b)` (Enter = none). Flag mode: `--fields survey.shp` (`--fields-layer NAME` for a
  GeoPackage with several layers).
- **A field-wise workbook only (no administrative units):** give the field survey itself at question 1. When the
  layer looks like a field survey (200 polygons or more, median polygon under 0.5 km2) and its field id is found, no
  level questions are asked:

  ```
     This layer looks like a field survey (1,250 fields, id: mill_name + field_id).
     Make the field-wise workbook, one row per field? [Y/n]:
  ```

  Enter = the levels are the id column(s) and the same file makes the `Field data` sheet (question 5b is skipped;
  only the carried columns are shown, Enter keeps them). `n` = the usual level questions. Flag mode:
  `--boundary survey.shp --fields survey.shp` without `--levels` does the same.
- The field survey may be the boundary file itself, or another layer (the usual case: boundary = administrative
  units, fields = the survey). With another layer, each field also gets the boundary unit that holds the largest
  share of its area (`(no value)` when it lies outside every unit).
- Field id: found without asking when it is clear (a column named like an id, e.g. `field_id`, or `name`, that is
  filled for most polygons and has many different values; columns holding the same values count as one; numbers
  with decimals, such as areas, are never the id).
- The id must really tell the fields apart. An id drawn as several polygons is fine when they are one field: close
  together (within 200 m) and with the same attributes. It is doubtful when its polygons differ in a text or
  whole-number column, or lie more than 200 m apart. A column fails when at least 5 ids and more than 20 % of the
  ids drawn as several polygons are doubtful (typical case: `field_id` starts again at 1 in each mill).
- Then the tool looks for two columns that together tell the fields apart: the id column plus a group column with
  few values (mill, group, zone). The pair that gives the most rows wins (best: every polygon its own row), then the
  group column with the fewest values. The sheet then has both columns (original headers), e.g. `mill_name` and
  `field_id`. Flags: `--field-id COLUMN` or `--field-id GROUP_COLUMN,ID_COLUMN`.
- When neither a column nor a pair works, question mode asks once (a column, two columns, or `0` = each polygon is
  one field, numbered in file order); flag mode stops and names `--field-id`.
- A given id that fails the rule is used as given, with a WARNING (`... probably does not identify the fields ...`).
- Columns carried: every column that has values, in file order, without the id column, GIS leftovers (`layer`,
  `path`, `Shape_Leng`, `Shape_Area`, `OBJECTID`, ...) and columns that only repeat the id. Question mode shows the
  list once: Enter keeps it, or type the names to leave out. Flags: `--field-columns a,b,c` gives the exact list.
- A field id drawn as several polygons is ONE row: areas summed, overlapping parts counted once, attributes of its
  largest polygon. A NOTE says how many ids have several polygons and how many of those have different attributes.
  Polygons without an id are one row `(no value)` (NOTE).
- Every field of the survey is a row, also fields without crop. Crop outside every field is normal (the map finds
  cane the survey misses): it is the row `(outside the field survey)`, before the `Totals` row.
- Later reports: the layer, the id column and the columns are stored in the workbook, so nothing new is asked. If
  the file was moved, question mode asks for its new place and flag mode stops with a clear message (give
  `--fields`). A changed file gives a WARNING; fields are matched by their id (a new id gets zeros for the earlier
  reports, a gone id keeps its row with the status `Not in the field survey` and no dates). Ids are matched the
  same way when they are written as a number in one report and as text in the next, or in another letter case.
  The id column (or the pair) must stay the same all season.
- Started in the middle of a season (the previous workbook has no field data): the sheet starts with this report,
  with a WARNING and a note in the sheet. Start and completion dates are then found from that report on. If that
  report is incremental the tool stops: the earlier harvest cannot be given to the fields (make the workbooks again
  from the first report with the field survey).

Columns of `Field data`, in this order:

| Column | Meaning |
|---|---|
| the id column (or the two id columns) | the field id, as in the survey |
| the carried columns | zone, variety, cane type, planting date, ... (dates are real Excel dates) |
| one column per level | only when the boundary is another layer: the unit holding most of the field |
| Survey Area | area of the field's polygons (overlaps once) |
| Crop Area in Field | crop mapped inside the field at the latest report (all codes) |
| per report | the same columns as `Stats`: `Crop Harvested on DD-MM-YYYY` (harvested in that period) and the other codes |
| Total Harvested Crop / Total Remaining Crop (date) | as in `Stats` |
| Total Harvested Crop % / Total Remaining Crop % (date) | share of the field's crop |
| Harvest Status | P = total harvested % rounded to a whole percent. No crop = `No Sugarcane Detected`; P = 0: `Not Harvested`; 1 to 99: `Being Harvested`; 100: `Harvested` |
| Harvest Start Date | the first report from which P stays at 1 or more |
| Harvest Completion Date | the first report from which P stays at 100 |

Status and dates are worked out the same way, so they never contradict each other. The result block gets a
`Field data check`: crop in the fields + crop outside every field must equal the report total; the sheet must give
the same totals per class as `Stats` on every report date (two different overlays, so this can really fail); no
field may hold more crop than its own area. It shows `OK` or `CHECK`, then the number of fields, those without crop
and the count per status. Without a field survey nothing changes.

### Columns of the table

| Column | Meaning |
|---|---|
| one column per level | the unit (field values) |
| Total Crop Area | all codes together at the latest report |
| Crop Harvested on DD-MM-YYYY | one per report: harvested (82) in that period only = cumulative 82 at that date minus at the report before (first report: the cumulative 82) |
| `<code>` on DD-MM-YYYY | one per other code of a report (not 81, not 82), right after that report's harvested column; area with that code at that date. Rename the header in Excel if you like; the next workbook keeps your title |
| Total Harvested Crop (date) | cumulative 82 at the latest report |
| Total Remaining Crop (date) | total crop minus harvested: every code other than 82 counts as remaining |
| Total Harvested Crop % / Total Remaining Crop % (date) | share of the total crop; the two add to 100 |

The last row is `Totals` (the percentages are computed from the totals).

### Language, formulas and decimals

- **Language.** `--language th` (question 8) writes the whole workbook in Thai: sheet names, headers, notes,
  dashboard texts, chart titles, status words and the `Totals` / outside rows. Names from your data (units, field
  ids, survey columns, level titles) are never translated. Class names you typed are translated when the tool knows
  them (Cloud = เมฆ, No Data = ไม่มีข้อมูล, Shadow, Smoke, Haze, Burnt, Water, Bare Soil, Other); any other name or
  a bare code such as 331 stays as it is. The Thai texts say "crop" in general words (พืช / พื้นที่เพาะปลูก), as
  the English ones do. Console messages stay English.
  Default English. A later report keeps the language of the previous workbook; choosing another one rewrites the
  whole workbook in it (a NOTE says so). All texts are in one table at the top of the script (`TEXTS`): a wording
  fix is one line. Thai cells use the font Tahoma (on every Windows / Office).
- **Both languages in one run.** `--language both` (answer `3` at the language question) writes two workbooks:
  one in English (to check the work) and one in Thai (for the client). The slow part (reading the layers and
  adding up the areas) runs once; only the writing is done twice. On Linux the two are written at the same time;
  on other systems one after the other. The two files hold exactly the same numbers. They replace the old files
  only when both are complete: if anything fails, the old files stay as they were.
  - File names: the output name you give is the base, and `_en` / `_th` is added: `--out stats.xlsx` gives
    `stats_en.xlsx` and `stats_th.xlsx`. A name that already ends with `_en` or `_th` is not doubled:
    `stats_th.xlsx` also gives `stats_en.xlsx` and `stats_th.xlsx`.
  - The joined boundary layer (several boundary files) is written once: `stats_boundary_levels.gpkg`.
  - Next report: give either file as the previous workbook. The run makes both files again, unless you choose
    one language. The question mode offers `3` (both) again.
- **Live formulas.** Cells that come from other cells are Excel formulas, so an edit in a period column updates
  the rest:
  - `Stats` and `Field data`, every row: Total Harvested = SUM of the period columns of the row; Total Remaining =
    MAX(0, Total Crop - Total Harvested); the two % = harvested (remaining) / total crop, empty without crop. Only the row's
    own cells, so sorting and filtering keep them right.
  - `Totals` rows: `SUBTOTAL(9, column)`: with a filter on, they add up the rows shown.
  - `Dashboard`: the tiles crop / harvested / remaining = SUM of the `Stats` columns, their % and the harvest pace;
    the progress table reads `Chart data`. `Chart data`: per unit, `SUMPRODUCT(EXACT(name) ...)` over `Stats` (the
    sum of that unit's rows, wherever they are after a sort); per date, the sum of the period column and the
    running total. `EXACT` compares the names as text, so it is used only when every unit name is text or a whole
    number below 10^15 and no two units show the same text (for example `Zone A` and `Zone A `, or a unit named
    like the outside row); otherwise these cells are plain values.
  - Values (not formulas): the areas measured from the layers (total crop, harvested in each period, other
    classes, survey area), the harvest status and its dates (they need the earlier reports), the estimated finish
    date, the key findings (sentences), the `Pivot` cells (Excel rebuilds them from `Stats`) and the hidden data
    sheet. Every formula is saved together with its result, so the file shows numbers at once in Excel,
    LibreOffice, Google Sheets and viewers; Excel recalculates on opening.
- **Decimals.** Every area is SHOWN with 2 decimals in acres, hectares, rai and m2 (`AREA_DECIMALS = 2` at the
  top of the script). Square kilometres keep their own 6 decimals (with 2, most fields would show 0.00).
  `--decimals N` sets one number for any unit. The cells hold the exact values, so sums stay exact. The choice is
  stored in the workbook and kept by the later reports. The console result keeps the unit's own decimals (acres 3).
  A small negative period that rounds to zero at the shown decimals is written as 0 (never `-0.00`); red cells and
  the warning list use the same rounding, and so does the "harvest complete" tile.
- **Percentages.** Every % cell holds a fraction with a % format (0.25 shows `25.0%`). The pivot table holds no %
  columns: a pivot adds them up, and a sum of percentages is no percentage. Read the % on `Stats` or `Field data`.

### Rules

- A report after the first one is either **cumulative** or **incremental**; both are accepted:
  - cumulative: it covers the whole crop area again, and its class 82 is everything harvested so far;
  - incremental: it covers only the cane that was remaining in the report before (this is what the
    post-processing tool gives when the previous remaining-cane layer is used as L1), and its class 82 is only the
    harvest since then. The tool adds it to what was harvested before and keeps the total crop area of the season.
  The tool tells the two apart row by row: a row where something was harvested before holds either its whole crop
  again or only what was remaining. It says which kind it took, and question mode shows the numbers and asks to
  confirm. When the rows do not agree it stops (flags: give `--report-kind cumulative` or `--report-kind
  incremental`; question mode: type `c` or `i`). A change of the whole crop area between two reports gives a WARNING.
  A change of a row's area of more than 0.01 % (and more than 0.01 of the unit) gives a WARNING with the rows.
- A harvested area that goes down gives a negative period value: it is written as it is, highlighted, with a WARNING.
- Units of the boundary layer without any crop in the reports: by default each is a row with zeros (empty
  percentage), so the table has as many rows as the boundary layer has units (plus the outside row). Question mode
  asks on the first report; `--empty-units drop` leaves them out. The choice is stored in the workbook and the
  later reports follow it. The result says how many such units there are.
- Crop outside every boundary polygon is kept in a row `(outside the boundary)` (when more than 0.001 of the unit).
  The table total must equal the report total: the result shows `OK` or `CHECK`.
- Boundary polygons that overlap: the first polygon in the file keeps the overlap, so crop is counted once (NOTE).
- A crop polygon inside one boundary polygon is taken whole; only polygons crossing a boundary edge are cut.
  Dirty shapes are repaired first (NOTE with the counts), as in the other tools.
- The same date cannot be added twice; a date earlier than the previous report is refused.

### The workbook

| Sheet | What it holds |
|---|---|
| Dashboard | title band; five tiles (crop, harvested, remaining, harvest pace per day, estimated finish date); key findings in plain sentences; up to four charts, each answering one question (Excel charts, editable); a progress table of the first level |
| Stats | the table at the finest level, frozen header, filter, Totals row |
| Field data | only with a field survey: one row per field id (see above) |
| Pivot | a real pivot table on the Stats table: one row per unit of the first level with its lower levels under it; columns = total crop, harvested in each period, total harvested and total remaining (the % columns are not pivot fields). The same numbers stay as plain cells with `--no-pivot` |
| Chart data (hidden) | the numbers the charts read; right-click a sheet tab > Unhide to see it |
| (very hidden) | a machine-readable copy of all numbers; the next run reads only this. Edit the visible sheets freely |

### Limits

- If Excel ever refuses the pivot table, run again with `--no-pivot`: the sheet keeps the same numbers as plain cells.
- Not opened in LibreOffice or Google Sheets during the tests (the formulas are checked by a small evaluator in
  `tests/formula_eval.py`, and their saved results by openpyxl). Thai text is checked as text, not on screen.

## Running the tests

```
pip install pytest
python -m pytest -q tests/
```

The tests take 2 to 3 minutes.

## More help

Step-by-step guide for analysts, with every question and message: [docs/SOP.md](docs/SOP.md).

## License

MIT. See [LICENSE](LICENSE).
