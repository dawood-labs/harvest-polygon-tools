# harvest-polygon-tools

Three small Python tools for harvest monitoring.
Tools 1 and 2 turn a classified raster into polygons of **remaining cane (81)** and **harvested (82)**.
Tool 3 turns one harvest report into an Excel workbook of statistics per boundary unit.

## What Tools 1 and 2 do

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
  With a cloud file, the area under the cloud gets class 232 (Cloud).
  It also checks that all classes together equal the area of L1.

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

or `pip install -r requirements.txt`. Shapely must be 2.0 or newer; 2.1 or newer is
recommended. With 2.0 the tools use another way where a function is missing, and a NOTE names the version.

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
8) Cloud polygons of this report: what they cover becomes class 232 (Cloud);
   area harvested in the previous report stays harvested (82).
   Cloud file (.shp / .gpkg / .geojson, or none) [none]:
Start? [Y = start, e = edit the answers, c = cancel]:
```

Question 7: for the first report type `none` (or press Enter when `[none]` is shown).
From the second report on, give the result file of the previous report. Put the report date in every file name
(`final_2026-01-15.shp`): when the date shows that a file is the report before, Enter offers it. Without a date the tool names
the file your last run wrote and asks: type `y` to use it, `n` for none, or a path. Enter alone asks again.

Question 8: Enter when the image has no cloud; else the file with the polygons you drew around the clouds.

Tool 2 always writes all classes in question mode (`--classes 81` or `82` exists in flag mode).
Use the same L1, the same UTM zone and the same unit in both tools.

### Flag mode (no questions)

```
python preprocess_classified.py --raster classified.tif --l1 L1.shp --out remaining_cane.shp --min-acres 0.2 --utm 47N --neighbors 4
python postprocess_remaining.py --final checked.shp --l1 L1.shp --out final.shp --sliver-acres 0.2 --utm 47N
python postprocess_remaining.py --final checked.gpkg --l1 L1.gpkg --l1-layer fields --out final.geojson --unit hectares --utm 47N
python postprocess_remaining.py --final checked_2.shp --l1 L1.shp --out final_2.shp --utm 47N --previous final_1.shp
python postprocess_remaining.py --final checked_2.shp --l1 L1.shp --out final_2.shp --utm 47N --previous final_1.shp --cloud cloud_2.shp
```

The last two lines are report 2: `--previous` is the result of report 1, `--cloud` the cloud polygons of report 2.
Several earlier reports: `--previous final_1.shp final_2.shp` (see "Previous report"). All cane is harvested and the
checked layer is empty: add `--all-harvested`; without it an empty layer stops the run.

`--min-acres` / `--sliver-acres` are always in acres (old scripts keep working).
`--min-area` / `--sliver-area` are in the unit of `--unit`; giving both forms is an error.
Exit codes: see "The last line and the exit code" below (0 = the result can be used).
Tool 2 also: 4 = the classes are NOT EQUAL to L1, 5 = the rule check found an area (see "Checks at the end"); the file is
written in both cases. Tool 3: 3 = the area check failed; the workbook is written. A crop total that is not
that of the last report is a WARNING with the change in area and percent, not an error.

Less common flags of Tools 1 and 2:

| Flag | Tool | Meaning |
|---|---|---|
| `--no-filter` | 1 | no majority filter |
| `--nodata VALUE` | 1 | value of the raster that means "no image", when the raster file does not say it (often 0) |
| `--keep-edge-gaps` | 1 | the cells at the border of L1 that a clip of the raster dropped stay empty (default: they take the class of the cell beside them, see "Checks of the raster") |
| `--majority-threshold majority` or `half` | 1 | how many of the neighbours must agree (default: majority) |
| `--keep-slivers` | 1 | keeps the pieces below the minimum size |
| `--no-sliver-rule` | 2 | keeps every small harvested piece as 82 |
| `--assume-l1-crs` / `--assume-crs` | 1 / 2 | a layer without a coordinate system is taken to be in that of the raster / of the other layer. Seldom needed: a missing .prj is taken as WGS 84. The tool advises it only when it can work |
| `--allow-non-utm` | all | accepts a projection for areas that is not a UTM zone |
| `--tile-size N` | 1 | edge of a tile in cells (default: planned) |
| `--processes N`, `--threads N` | 1, 2 | how the work is divided (default: planned from cores and memory) |
| `--max-memory-gb N`, `--memory-buffer-gb N` | 1, 2 | memory the tool may use, and memory it leaves free |
| `--memory-mode auto`, `desktop` or `container` | 1, 2 | how the free memory is read (default: auto) |
| `--summary-line` | 1, 2 | also prints `SUMMARY key=value` lines for scripts |
| `--class-field NAME` | 2, 3 | the field with the classes, in a layer without `predicted` or with no class in it. In Tool 2 for every layer that has the field: checked layer, L1, previous report, cloud file, the layer of `--check`. L1 is read as a report by it only when it holds nothing but classes there (empty rows = remaining cane) |
| `--check-layer NAME` | 2 | layer of the `--check` file when it has several |
| `--ask` | all | question mode, also when flags are given |

Run `python <tool>.py --help` to see every flag.

## Inputs and outputs

| Tool | Input | Output |
|---|---|---|
| Tool 1 | classified raster (cane value 1 by default, change with `--cane-value`), L1 layer (.shp, .gpkg, .geojson or .json) | cane polygons, class 81 |
| Tool 2 | your checked remaining-cane layer, the same L1, optional previous report and cloud polygons (same formats) | polygons of class 81 and 82, and 232 with a cloud file |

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
- Class codes: `81` = Remaining cane, `82` = Harvested, `232` = Cloud (only with a cloud file).
- Output format: shapefile (.shp), GeoPackage (.gpkg) or GeoJSON (.geojson / .json). A shapefile cannot be bigger than 2 GB, so use .gpkg for very big results. GeoJSON is about 2.5 times larger than a shapefile; it follows RFC 7946 (no crs member = WGS 84, outer rings counter-clockwise) and keeps every coordinate exactly (no rounding).
- A GeoPackage with several layers: the tools use its only polygon layer; otherwise question mode lists the layers and asks, and flag mode needs `--l1-layer NAME` / `--final-layer NAME` / `--previous-layer NAME`. A GeoJSON file without a crs member is WGS 84.
- The RESULT block shows a `% of area` column (Tool 1: share of the cane inside L1; Tool 2: share of 81 + 82, and the changed small pieces as a share of L1).
- Tool 2 prints an area check: the area of L1, of every class, their total and the difference, then `EQUAL` or `NOT EQUAL`.
- **Which field is the class** (one rule for all layers and all tools):
  1. A field named `predicted` (any case) is always the class. An empty value means remaining cane.
  2. Without `predicted`, one of these names (any case) is used, when it holds only classes (81, 82, 232, words such as
     `Harvested`, or empty): `class`, `classes`, `class_id`, `classid`, `class_name`, `classname`, `pred`, `predict`, `prediction`, `label`, `gridcode`, `dn`. A FIXED line names it.
  3. Two such fields that say different classes: the run stops and names both.
  4. Any other field (`code`, `status`, `category`, `block`, `zone`, `id`, `old_class` ...) is never used by itself. Name it with
     `--class-field NAME` when it is the class (Tools 2 and 3).
  5. A previous report, the layer of `--check` and the report of Tool 3 must hold classes. When their `predicted` holds none and
     exactly one field of the list does, that field is used with a WARNING. When two or more fields of the list do, Tool 2 stops and
     names them; Tool 3 goes on (all of it remaining cane) and a WARNING names the fields. This is asked only when `predicted` is empty in every row.
     Without any class field the run stops.
  6. The checked layer may have no class: then all of it is remaining cane.
  7. A WARNING names a field that perhaps holds the classes. It is not used. It comes in two cases, both only when
     `predicted` is missing or empty in every row: a field of the list holds 82 or 232 beside other values; or a field with another
     name holds nothing but 81, 82, 232 or class words, and at least one row says harvested or cloud (in a cloud file: that it is no
     cloud). This holds for the checked layer, L1, the previous report and the cloud file. When any row of `predicted` has a value, no other field is looked at. Other numbers and words give no line.
- The rows of the checked layer: class 81 or no class = remaining cane. 82 = harvested: not used as remaining cane, a
  FIXED line gives count and area. 232 = cloud: used like a cloud file. Any other class = remaining cane, with a WARNING.

### Previous report (report 2, 3 ...)

Why: Tool 2 turns small harvested pieces (0.2 acres or smaller) that touch remaining cane into remaining cane.
In report 2 such a piece can be area that was already harvested in report 1.
Without the previous report it would come back as remaining cane, and the statistics would show a negative harvest.

What `--previous` does, step by step:

1. It reads the previous report's result and keeps the polygons with `predicted` = 82 (harvested).
   Other classes (81, cloud, no data) are not used. A file in another coordinate system is reprojected;
   broken shapes are repaired (a FIXED line says how many).
2. After the sliver rule, every remaining (81) polygon is cut by those harvested polygons.
   The shared area becomes 82. The new 82 pieces are merged with the 82 polygons they touch.
3. Only area inside this L1 can change. Harvested polygons of the previous report outside this L1 are not used.
4. 81 + 82 still equals L1. The two layers never match to the millimetre (other vertices, a projection
   round trip), so a part narrower than 1 cm on average is not moved: no slivers are made.

The RESULT block gets a section `Previous report (its harvested area stays harvested)`, for example:

```
Previous report (its harvested area stays harvested)
  Harvested before, on this L1                      950    1,250.000
  Remaining in this run, made harvested              40        8.500  (0.1 % of L1)
```

The first row is the previous report's harvested area that lies on this L1 (a row `outside this L1 (not used)`
appears when some lies outside). The second row is the area that came out as remaining cane in this run but was
harvested before; it is 82 now.

When harvested land came out as remaining cane in patches wider than 10 m and larger than 0.2 acres, a FIXED line gives the
three biggest places, and all patches are saved in `check_harvested_before.gpkg` in the work folder (not with `--clean`).
Strips thinner than 10 m only mean that the outlines of the two reports differ; a NOTE gives their area.

Several earlier reports: give all of them. The harvested area of every one stays harvested, also when the last report
shows it as cloud. The order does not matter when the file names hold dates; without dates, give the last report last.

A wrong 82 in the previous report is carried forward into every later report. The tool takes a delivered report as it is
and never corrects it.
`Settings used` shows the previous file (`Previous    : none (first report)` for report 1).

Clear errors stop the run: the previous file has no class field (see "Which field is the class"), it holds none of the classes 81, 82 and 232 (for example
the crop layer itself), it is the FINAL or L1 file, no polygon of it lies on this L1, or it has no 82 and covers only a part
of L1 (a remaining-cane layer, not a report). Every earlier report is checked in this way, not only the last one.
A report that shares less than 5 % of its area with this L1 (and less than 5 % of L1) is of another area and stops the run;
less than 50 % of both gives a WARNING.
A WARNING says when its total is not equal to this L1 (with the area added and removed; the new L1 is used), when it has the same
size as this L1 but covers other land, when it is later than this report, or when a later report lies beside it.
The dates in the file names show the season. The run stops when the latest earlier report is more than 240 days older than this one, or
when one earlier report is more than 240 days older than the next one: its harvested land belongs to another season. Give the
previous report of this season, or none for the first report. All reports of one long season can be given together.
A date such as `01-12-2026` can mean 1 December or 12 January. When only one of the two readings is in another season, the run goes on
with a WARNING that gives both. Name the files with the year first (`2026-01-12`) and the question never comes up.
Without a previous report the last WARNING says that the rule "harvested never goes back to remaining cane" was NOT
applied. It names a report beside your files only when the date in its name shows that it is earlier (at most 240 days) and it lies on this L1.

### Cloud (class 232)

Under a cloud the image shows nothing, so the class cannot be read. Give the polygons drawn around the clouds
(`--cloud`, or question 8; `--cloud-layer NAME` for a GeoPackage with several layers). No attributes are needed.

1. Harvested (82) in the previous report and under the cloud: stays 82.
2. Everything else of L1 under the cloud: becomes 232.
3. Outside the cloud nothing changes. Cloud outside L1 is not used.

The cloud is cut exactly where it was drawn, also when it is a big box with very long edges.

The cloud is the last step, after the sliver rule and the previous report, so nothing changes a 232 afterwards. A small
82 piece left beside a cloud stays 82. Without a previous report everything under the cloud is 232.
All polygons of the cloud file count as cloud. One exception: the file is a harvest report. It is one when its class field
(`predicted`, or a field such as `class`) holds nothing but 81, 82 and 232, as numbers or words:

- with 232 beside 81 or 82: only its 232 polygons are used as cloud, and a FIXED line says so;
- with 81 or 82 and no 232: the run stops. Give the cloud polygons, or no cloud file.

A class field with other values beside these can give a WARNING ("looks like a harvest report"); all polygons are used then.
Two more cases give a WARNING, and all polygons are used: the class field holds different values (for example `DN` 0 and 1: the clear
ground may be in the file too; delete those polygons), or a field with another name looks like the class of a harvest report and says
that some polygons are no cloud (name it with `--class-field`, or delete the others). `--check` treats the cloud file in the same way and gives the same lines.
A cloud file that is the checked layer itself, L1 or a previous report also stops the run. When 90 % or more of the remaining cane
becomes 232, a WARNING gives the area and says how many cloud polygons have the shapes of the checked layer.
Without a cloud file, land under a cloud is counted as harvested, and harvested land never comes back: a WARNING says so.
When the new harvest is more than 15 % of the standing cane, a WARNING gives the three biggest places; the ten biggest are
in `check_new_harvest.gpkg` in the work folder. The result is not changed by it.

### Checks at the end (Tool 2)

- `Area check`: L1, each class, the total, the difference. `EQUAL` allows only numerical noise: half of the last decimal
  shown, the removed noise pieces (each below 0.01 m2) and one millionth of the L1 area.
- `Rule check`, measured in the saved file: harvested before but not harvested now = 0; under the cloud but neither
  232 nor harvested before = 0; cloud (232) outside the cloud polygons = 0.
- `NOT EQUAL` or `NOT OK`: do not use the file; the exit code is not 0.

### Why two area numbers can differ a little (not an error)

The tools say most of these themselves, in the result block: Tools 1 and 2 after the area check, Tool 3 at the end.

```
Area notes (why two area numbers can differ a little; none of this is an error)
  Total with all decimals: 28.466540 acres.
  The field area_ac adds up to 28.466: rounding each of the 29 polygons to 3
    decimals changes the total by -0.001 (never more than 0.015).
  In an Excel with 2 decimals the same total reads 28.47.
  Measured on the flat map of UTM zone 31N. On the ellipsoid (for example QGIS
    $area) the same polygons give about 28.489 (+0.023, +0.08 %).
```

| Reason | Usual size |
|---|---|
| Rounding in the layer: every polygon has 3 decimals (m2: 1, km2: 6) | at most 0.0005 per polygon; 100,000 polygons: at most 50, in practice well below 1 |
| Rounding in Excel: 2 decimals are shown, the cells hold all of them | at most 0.005 per row that is added by hand |
| Flat map (UTM) against the ellipsoid (QGIS `$area`) | flat is 0.08 % smaller in the middle of the zone and up to 0.2 % larger at its edge |
| Another UTM zone | about 0.2 to 2.5 % in the zone next to the right one, more farther away; use one zone for every report |
| Unit factors: 1 acre = 4046.8564224 m2, 1 rai = 1,600 m2, 1 hectare = 10,000 m2 | 4047 instead of 4046.8564224: 0.004 % |
| L1 polygons that overlap are counted once | the shared land; the line `L1 polygons overlap; adding them one by one gives ...` |
| Shapes that cross themselves are repaired | mostly 0; a change above 1 m2 is a WARNING with the place |
| Pieces under 0.01 m2 are dropped | a few hundredths of an acre, also in very big layers |
| An area field made by other software, in another coordinate system, or before the shapes were edited | often 0.1 to 1 %; the line `Field area_ac of the ... adds up to ...` (only area_ac, area_ha, area_rai, area_m2, area_km2 are looked at) |
| Crop outside the boundary units (Tool 3) | the line `... of crop lie outside every boundary unit`; it is in the total, but in no unit |

The checks (`EQUAL`, `OK`) and the WARNING lines compare areas with all decimals, so rounding never causes one. When a difference
shows under `EQUAL`, the line below it says `Rounding explains none of this difference (both areas have all decimals); it is inside the
allowed limit.` When another line of the run reports a difference between two areas, the last line of the notes says `Rounding explains none of the
differences reported above: those areas have all decimals.` When an area check failed, the title is `Area notes (what rounding and the way
of measuring can and cannot explain)`.
The line about an area field compares it with the shapes measured one by one. When polygons of the cloud file overlap, one more line
gives the land that is counted once.
`NOT EQUAL` is never one of the reasons above: do not use that file.

### Input problems the tools fix by themselves

When a problem is certain and the fix is safe, the tool fixes it, goes on and prints one line
`FIXED: <what was wrong> -> <what the tool did>`. `Settings used` counts them. The input files and their folder are never
changed: a zip is unpacked, and a missing .shx is made again, in `<output name>_work/inputs`. Before the output is known
(question mode, Tool 3) the copy goes to the temporary folder of the computer, `harvest_tools_inputs`.

| Problem | What the tool does |
|---|---|
| broken, empty or doubled shapes, overlaps in the checked layer | repairs, ignores or counts them once |
| an invalid outline (the shell or a hole crosses itself or each other) | repairs every ring on its own, so a hole stays a hole; the line gives the area change; a shape that changed by more than 1 m2 gets a WARNING with its place |
| two polygons of the written file overlap | cuts them, writes the file again and checks it again |
| a zip file with one layer | unpacks it in the work folder and uses the layer |
| the .dbf / .shx / .prj was given, or the name without its ending | uses the .shp |
| no .shx file, or a damaged one (also one that is cut short or misses entries) | makes it again from the .shp |
| a file with empty or missing parts (a copy that was cut off, also at full size) | stops and names the file and the first empty shape or row. A WARNING when only a number is missing in one row |
| a GeoPackage still open in another program | reads a copy with the last edits in it; your file is not touched |
| a GeoPackage that was not closed well (a program stopped while it was saving; there is a `-journal` file) | reads a copy as it was before that last change; your files are not touched |
| a missing .prj | takes the layer as WGS 84: in degrees, or in the UTM zone that puts it on the other layers (also the zone beside). The FIXED line gives the system. Metres and degrees may be mixed: the one UTM zone that fits is taken. When L1 (for Tool 3: the boundary) is in an older system, the layer is tried in both systems and the one with the larger share on L1 is taken (at least 5 points larger, else WGS 84). When the other one would also put 10 % or more on L1, a WARNING gives both systems, both shares and the metres between them: look at the result once on a map, or save the layer with its .prj. The same for a raster without a coordinate system |
| a shape that cannot be read at all | leaves it out with a WARNING (an outline that is only not closed is closed) |
| no .dbf file | goes on for L1 and the cloud (only shapes are needed); the checked layer gets a WARNING; stops for a report |
| a wrong coordinate system (metres called degrees, or the other way) | uses the one of the other inputs, only when that puts the layer on them |
| names with the wrong letters (all tools) | a shapefile names its code page in the .cpg file, or in the .dbf. Every usual spelling is understood: `874`, `ANSI 874`, `windows-874`, `TIS-620`, `1252`, `ISO-8859-1`, `UTF-8`, `65001` ... That page is used, unless it cannot be right for these names (for example Thai or UTF-8 names in a file that says 1252): then they are read as Thai, UTF-8 or 1252, with a FIXED line (`read as Thai (cp874)`, `read as UTF-8 (12 names)`). A file that names no page is read as UTF-8 or Thai when the names prove it. When it is not certain, the names stay as they are and a WARNING shows one of them. A few damaged names never change the others. A page that no shapefile can have (`UTF-16`) is not used, with a WARNING |
| the wrong UTM zone | uses the neighbouring zone, when the layer lies on the others only there; a WARNING names both zones and asks to look at the result on a map. L1 is trusted. The cloud file is put right in the same way |
| latitude and longitude exchanged | puts them in order, when they cannot be right as they are: a latitude above 90, or a layer more than 500 km from L1 that lies on L1 when exchanged. Every file is looked at by itself |
| two inputs are two layers of one GeoPackage (Tool 2) | reads each by its layer name |
| a file with several layers, one with polygons | uses that one |
| the class is text (`"82"`, `"82.0"`) | reads it as a number |
| no field `predicted`, but one field of the list in "Which field is the class" holds only classes | uses it. A WARNING with polygons and acres names a field that only perhaps holds classes: it is not used |
| the class is a word: Harvested, Remaining, Remaining cane, Cloud (any case), also with its code: `82 - Harvested`, `Cloud (232)` | reads it as 82, 81, 232 |
| polygons twice in the previous report | counts them once |
| an empty cloud file, or one without a polygon that has an area | goes on without cloud |
| Tool 2: a harvest report with 232 was given as the cloud file | uses only its 232 polygons |
| Tool 2: harvested (82) rows in the checked layer | they are not used as remaining cane |
| Tool 2: L1 is a report that holds 82 | that land stays harvested; a WARNING when the 82 stands beside other numbers and is not used |
| Tool 2: the checked layer is a copy of L1 with classes typed into its table | uses the classes (a plain copy of L1 stops the run) |
| Tool 2: L1 is only the remaining cane of a previous report that has cloud | adds the land under that cloud to L1 |
| the output is open in another program, or would replace an input | writes beside it, with `_new` in the name (`_new2`, `_new3` ... when that name is used: a made-up name never replaces a file) |
| the output folder does not exist | makes it, with all missing levels |
| the path is too long for Windows | makes the work folder in the temporary folder |
| the result is too large for a shapefile | writes a GeoPackage |
| a work folder locked by a run that ended early | removes the lock |
| a shape that cannot be cut exactly | cuts it on a fine grid (0.1 mm to 1 cm) |
| shapes that cross themselves after the projection to degrees | makes them again on the same ground |
| Tool 2: the saved file does not add up to L1 or breaks a rule | cuts what is double or outside L1, fills gaps with the class of the run, sets 82 and 232 again, writes and measures again (at most twice); what is left is named with the 5 biggest places |
| Tool 3: the two previous workbooks (boundary, fields) are mixed up | uses the right one when it is in the same folder; a WARNING when the two come from different versions of the report. When the right one is not there, counts the history again from the earlier report layers (FIXED) |
| Tool 3: the previous workbook is damaged, or was merged by hand | counts the history again when the workbook still shows the dates of the season (its column titles) and exactly the layers of these reports are there; else (also when its sheets do not name the same reports) it stops, names the dates found and missing and the workbook of the season that is probably meant (question mode offers it); it never uses another workbook by itself |
| Tool 3: the previous workbook is deleted or cannot be read at all | stops in the same way, unless another workbook of the same report shows the dates of the season, or you say that the layers found are all of the season (`--earlier-reports-complete`) |
| Tool 3: an earlier report layer has a wrong or no coordinate system | puts it right like every input. When it fits nowhere: stops when its numbers are needed, else a WARNING and the stored numbers stay |
| Tool 3: units only got other names (the same shape, or the same unit area and crop area, one to one) | the history goes on under the new names, also for several units at once; every other case is a WARNING. Units that exchanged their names (two, or several in a ring) give a WARNING too |
| Tool 3: an earlier report layer was edited after its workbook was made, or the boundary was changed | counts the earlier reports again, when their layers are found. An edited layer is accepted when its name holds its date, or when its class totals show that it still is the same report (a small edit). When it looks like another report, or lies between two: the stored numbers stay, with a WARNING; make the workbook of that date again, and then the later ones. Harvest that went back is then looked for with the last report that is sure; a NOTE gives what only the doubtful file shows. When the new report has harvested and other land drawn on top of each other, a WARNING gives the largest possible error |
| Tool 3: field ids were changed in the survey during a season | counts the fields again when the layers of the earlier reports are there; else a WARNING says how much too high the harvest in `Field data` can be (`Stats` is right) |
| Tool 3: a damaged file in the boundary folder | leaves it out when it is not needed (NOTE, or WARNING when it may be a boundary file); stops when a level could be missing. `--levels` says which levels are needed |
| Tool 3: polygons of the report overlap | counts the place once: 81 before 82, but land that was 82 in the report before stays 82 |
| Tool 3: classes as words (`Harvested`, `Remaining Cane`, `Cloud`, `82 - Harvested`) | reads them as 82, 81, 232 |
| Tool 3: a Buddhist year in the date (2569) | takes the common year (2026) |
| Tool 3: names that were saved with the wrong letters in a GeoPackage or GeoJSON (Thai or accented letters) | repairs them when that is certain for all of them; else keeps them, with a WARNING |
| Tool 3: unit names or level fields in other case, with other spaces, or cut to 10 letters | matches them with the previous workbook |
| Tool 3: another unit or projection than the season | converts the earlier areas to the unit of the run; keeps the projection of the season |

When it is not certain, the tool goes on and prints `WARNING: ...` with what to check: a layer that looks shifted by 5 to
30 m, a checked layer that covers more land than L1 (perhaps the two files were exchanged: the tool uses them as you gave them),
a UTM zone far from the data (all areas are then too large), a polygon with a corner that is not a number (its row and place are
given, its land is not in the result), a polygon very far from all others, rows without a shape but with an area, names that cannot be read, an input that was
changed during the run. It stops only when no correct result is possible, and says what to give instead: for example a
damaged or half copied file, inputs of two areas, a previous report without its .dbf.

### The last line and the exit code

The first line shows the version. The three scripts belong together: a WARNING says when their numbers differ
or when one of them has no version number (an old file).
The last line of every run is `RESULT: OK`, `RESULT: OK WITH WARNINGS: ...` or `RESULT: NOT OK: <why>`. Question mode gives the
same exit code as flags:

| Code | Meaning |
|---|---|
| 0 | the result can be used |
| 1 | stopped, but not because of an input: not enough memory, a full disk, a file without permission, or a problem the tool does not know. One line says what happened; `The details for support are in ...` names a text file to send |
| 2 | stopped: a wrong flag or input, nothing was written |
| 3 | written, but the geometry check (Tools 1 and 3: the area check) found a problem |
| 4 | Tool 2: written, but the classes do not add up to L1 |
| 5 | Tool 2: written, but a rule is broken. |
| 130 | stopped by the user |

### Check a finished layer (for example after editing it by hand)

```
python postprocess_remaining.py --check result.shp --l1 L1.shp --previous previous_result.shp --cloud cloud.shp
```

Give `--previous` (one or several reports) and `--cloud` when that report had them. The tool looks for overlaps, land outside L1, land of L1 without a
polygon, rows without a shape, polygons with a corner that is not a number, and harvested land that is not 82 any more. The cloud file and the date of the previous report are checked as in a normal run. The layer itself is never changed. When something
could be repaired, a copy `<name>_checked` is written beside it (or at `--out`): harvested land of the previous report is put
back, land under the cloud is 232 (what was harvested before stays 82), double land is cut (see below), and an area column that does not fit the shapes is measured again. A copy never replaces a file: when the
name is used, it is `<name>_checked_2`, `_checked_3` ...; when the folder cannot be written, the copy goes to the temporary
folder and the line says where. Class 232 outside the given cloud is named with the places, the class is not changed: a WARNING when the work
folder of the run shows that it was drawn later, else a NOTE. Land without a polygon whose class is not known is not guessed: a
WARNING names the 5 biggest places (area, longitude, latitude) and the result is NOT OK. The copy keeps all fields of the
layer; the class is written in `predicted` and the area field is measured again. A piece that was filled in has no other values.
Polygons with an empty `predicted` count as remaining cane (81), as in a normal run; a WARNING gives their number and area.

Land that lies in two polygons gets one class, in this order: 82 when the previous report has it as harvested; 232 when it lies
under the cloud; else 81 before 82 before 232. The FIXED line gives the acres for each pair of classes and the class they got.
A WARNING with the biggest places comes when 82 became 81 and no previous report shows it as harvested, or when 232 got another
class because no cloud file was given. If the land was harvested, cut it out of the 81 polygon and check again.

`--check` uses `--workers`, `--processes`, `--threads`, `--max-memory-gb` and `--memory-buffer-gb`, and prints the memory and
threads it uses. A very large layer (about 250,000 polygons, 6 workers) takes 2 to 4 minutes and 8 to 9 GB. A WARNING comes when
the inputs may need more memory than allowed.
A layer made by an earlier version with a cloud drawn as a big box can show a line about 232 outside the cloud: run Tool 2
again to correct it.

### Checks of the raster (Tool 1)

The raster must be a class map: one band, whole numbers, at most 30 different values, cane = 1 (or `--cane-value`),
not rotated, covering all of L1.

| Problem | What the tool does |
|---|---|
| the raster and L1 were exchanged (flags) | FIXED: uses them the right way round |
| no coordinate system, or one that cannot be true (metres called degrees, or the other way) | FIXED: uses WGS 84 (its UTM zone beside L1), or the one of L1, when the raster then lies on L1; else stops. When L1 is in an older system and both places are possible, a WARNING gives both and the metres between them |
| the raster and L1 say two different UTM zones and lie on each other only when one zone is wrong | trusts L1: reads the raster in the zone of L1 and goes on, however small the shared part is. One WARNING names both zones and asks to look at the result on a map; when the two also name two datums, each keeps its own. Stops, and names both zones, only when they lie on each other in neither zone |
| L1 names no UTM zone (for example degrees) and the raster lies on it only in the zone beside its own | the same: that zone is used, with a WARNING |
| several bands | band 1 is used when it holds the cane value. Without it: FIXED, uses the only other band that holds the cane value and other classes. Stops with the values found when no other band has it, when several have it, or when the only one holds nothing but 0 and 1 (or 0 and 255): that can be a map of valid data. Save the class band as its own file then |
| band 1 holds only 0 and 1, and another band has 3 to 20 different whole numbers without the cane value | band 1 is used, with a WARNING: the other band looks like a class map. If it is, save it as its own file and give its cane value with `--cane-value`. A band of 0 and 1 (or 0 and 255) and a confidence band give no line |
| four bands of the type byte: the file marks band 4 as transparency | used as transparency only when it holds nothing but 0 and 255 (a NOTE gives its share). With any other values it is not used: a WARNING lists them, and band 1 alone decides |
| band 1 is marked as transparency | FIXED: the next band is the class map |
| the cane value is marked as "no data" | FIXED: reads it as cane when the raster has other values too; else stops |
| no cell with the cane value | stops and lists the values found with their share |
| decimals, or more than 30 different values (an image, a probability) | stops |
| a part of L1 lies outside the raster | WARNING with the area and the biggest places: Tool 2 would count it as harvested |
| empty cells inside L1 ("no data" value, no number, or left out by the mask or transparency band of the raster, of any number type; only 0 is transparent, a value above 0 is image) | WARNING with the area and up to 3 places: this land is not cane, so Tool 2 counts it as harvested unless its cloud file covers it |
| cells at the border of L1 without a class, because the raster was clipped along L1 (their centre lies outside L1, a part of them inside; also one cell beyond the edge of the raster) | FIXED, with the number of cells and the acres: each takes the class of the cell beside it. `--keep-edge-gaps` leaves them empty |
| an uncompressed raster ends in rows that hold only 0, and 0.2 acres or more of L1 lie there | WARNING `the end of the raster is empty from row N`: if the copy was cut off, copy it again. The result does not change |
| the raster has no "no data" value, and the value 0 lies inside L1 (0.2 acres or more) | NOTE with the area; the result does not change. When 0 means "no image", run again with `--nodata 0`: these cells are then empty |
| filter and minimum size remove more than 10 % of the cane | WARNING with both parts |
| the same raster as in the last finished run, another output name | WARNING with the date and name of that run; only a NOTE when a setting or L1 changed too |

Less than 0.1 % of L1 outside the raster or empty gives a NOTE. The result block always shows the cane in the raster, after
the filter and after the minimum size. Cells count when their centre lies in L1.

**A raster that was clipped along L1.** A clip keeps a cell only when its centre lies inside L1. The other cells on the
border lose their class, although a part of them is field. Without a class that thin strip would count as harvested, and
together with a small harvested patch beside it, it could be more than the 0.2 acre limit of Tool 2. So Tool 1 first gives such a cell the
class of the cells beside it (inside L1, with a class in the raster): cane when most of them are cane, else not cane. It goes
one cell far, never more. An empty cell with its centre inside L1 is a real hole in the image and stays empty, and a cell that
has a class is never changed. The raster file is not changed. The tool must know which cells are empty: when the clip wrote 0 there
and the raster has no "no data" value, run with `--nodata 0`.

### Geometry guarantee

Every output feature is one valid 2D Polygon: no MultiPolygons, lines, points, null or empty shapes, no self-intersections (GEOS rules), no repeated vertices and no overlapping polygons.
Just before writing, a quality gate repairs or drops what breaks these rules (same class overlaps are merged, between 81 and 82 the 81 wins).
After writing, the tool reads the saved file again and prints a `Geometry check` section; every row must say `OK`.
Dirty inputs are accepted: only their polygon parts are used, and a line says what was repaired or ignored, for example `FIXED: L1: shapes with problems -> 12 invalid polygons repaired (area unchanged).`

## What happens when you run it again

The tool finds the earlier run and asks: `Continue the last run with these settings? [Y/n]:`

The memory of the last run is kept in the folder of the script (in a hidden sub-folder `.harvest_tools`), not on
the computer. One folder per area, with its own copy of the three scripts, means its own memory: a copy never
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
- The polygons and their areas are the same on every machine and for every tile layout. A brute-force test checks this.
  Only the order of the rows, the first corner of an outline and a few extra corners on straight edges can differ.
- Work saved by another version of the tool is never used: it is computed again.
- The tool writes the output under a temporary name and swaps it in at the end.

## Verified results

Checked on a real sugarcane area (a raster of 10 m cells and some ten thousand field polygons):

- Tool 1 gives the same polygons as the older step-by-step script. Exactly 1 polygon differs, by 0.007 acre.
  The cause is a raster-edge rule of the majority filter.
- Tool 2, run on a real final file of the old workflow, reproduces it: the totals differ by 0.001 acre, the shapes by about
  0.01 acre.
- Remaining + harvested equals the L1 area.
- Speed: the step-by-step script took 192.6 s. Tool 1 takes about 6 s on a 16-core server and 13.8 s on a 12-core laptop with
  under 3 GB of free memory. Tool 2 takes 31.4 s on that laptop (about 15 s on the server).
- More than 1,000 automated tests, run with shapely 2.0 and 2.1.

## Known limits

- The 8-neighbour majority filter and the raster-edge rule follow the Esri documentation.
  They were not compared with an ArcMap output.
- With very little free memory (under about 2 GB) the tools can use somewhat more than planned.
- The tools were checked on a few areas only, all of them sugarcane.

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
- The class field is `predicted`; without it one of the names in "Which field is the class" is used when it holds only classes
  (FIXED). Else question mode lists the fields and asks; with flags the run stops: name the field with `--class-field`.
- The date comes from the file name (`2026-01-15`, `15-01-2026` or `20260115`) when it holds one. Put the date in every report
  name: only then can a corrected earlier report be counted again by itself.
- With a previous workbook, the level fields must be the same as in it. Another unit is converted, and the projection of the
  season is kept (a FIXED line says so).

**One file per level.** Often each level is its own file (for example a region file with 1 polygon, a province
file with 4, a district file with 20, a subdistrict file with 90; each with one name field). Give them all at
question 1 (separated by `;`, or drag them into the window), or give the folder that holds them. There is no need
to join them in a GIS first. The tool works out the rest and shows one summary:

```
1) Boundary layer (.shp / .gpkg / .geojson; several files, one per level, or a folder also work): D:\data\levels
   Levels found: Region (1 polygon) > Province (4) > District (20) > Subdistrict (90)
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
- Join, crossing levels (small units cut by the line of a bigger level, e.g. blocks that lie in several villages): the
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

`--date` = the date of the report. Without it the date in the file name is used (or in the name of the chosen layer of a
GeoPackage with several layers), and a NOTE says which. The flag is needed when the name holds no date, or two.

`--earlier-reports-complete` = only when the `--previous` workbook is deleted or cannot be read, or when its sheets do not name the
same reports. Give the path it has or had with `--previous` and add this flag to say: the earlier report layers found beside it are ALL earlier reports of the season. The
history is counted again and a WARNING names the dates used. Without the flag the run stops and lists the dates it found.
Question mode asks the same: `Are these ALL earlier reports of this season?`.

How the tool finds the layer of an earlier report: the file is named like the new report, with the other date. Example: the new report is
`HM2_2026-01-15.shp`, so the layer of 5 January is `HM1_2026-01-05.shp` or `HM2_2026-01-05.shp`. When a layer is missing, the message gives the name
it looks for. Put a copy of the earlier layer with that name beside the new report and run again. A layer with another kind of name is
taken by itself only when its name holds that date and no other, it holds only the classes 81, 82 and 232, and it covers the same land.

Other flags: `--class-field`, `--class-names 282=Cloud`, `--unit`, `--utm`, `--no-pivot`, `--boundary-layer`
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
| per report | the same columns as `Stats`: `Crop Harvested on DD-MM-YYYY` (harvested in that period) and, for the latest report only, the other codes |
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
| `<code>` on DD-MM-YYYY | one per other code (not 81, not 82) of the latest report only, right after that report's harvested column; area with that code. Such land in an earlier report counts as remaining cane and has no column. If you rename the header, keep the ending ` on DD-MM-YYYY`: the next workbook then uses your name for that code |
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
  The warning list of the kept harvest uses the same rounding, and so does the "harvest complete" tile.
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
- **Harvested stays harvested.** A period is never negative. When a report shows less harvest than an earlier one, the
  earlier harvest is kept and the period shows 0. A WARNING names
  the rows and the area. Earlier harvest is kept in each sheet row by row, so `Field data` can show another total
  than `Stats`: a WARNING gives the difference and the check line shows `CHECK`.
- **Another season.** The run stops when the previous workbook is surely of another season: its last report is more than 240
  days older than this one, or more than 120 days older and its season began more than 330 days ago. Give the right workbook,
  or none for the first report of a season. The dates in its titles and in its name count too, so this also works when its hidden
  sheet was deleted. Any other pause of more than 120 days gives one WARNING.
- Polygons without a class count as remaining cane (WARNING with their number and area).
- The last line of a run is `RESULT: OK`, `RESULT: OK WITH WARNINGS: ...` or `RESULT: NOT OK: <why>`.
- Class 232 gets the name `Cloud` by itself. It counts as remaining cane; only the cloud of the latest report has its own column.
- Units of the boundary layer without any crop in the reports: by default each is a row with zeros (empty
  percentage), so the table has as many rows as the boundary layer has units (plus the outside row). Question mode
  asks on the first report; `--empty-units drop` leaves them out. The choice is stored in the workbook and the
  later reports follow it. The result says how many such units there are.
- Crop outside every boundary polygon is kept in a row `(outside the boundary)` (when more than 0.001 of the unit).
  The table total must equal the report total: the result shows `OK` or `CHECK`.
- Boundary polygons that overlap: the first polygon in the file keeps the overlap, so crop is counted once (FIXED, with
  the names of the units; NOTE when it is less than the shown decimals).
- Long straight edges of a boundary in degrees are followed as they are drawn (a point every 250 m), so the crop beside them goes to
  the right unit. A boundary in metres is not changed.
- A crop polygon inside one boundary polygon is taken whole; only polygons crossing a boundary edge are cut.
  Dirty shapes are repaired first (FIXED, with the counts), as in the other tools. Shapes that are right in the file and cross
  themselves by a hair only in the projection for the areas give a NOTE.
- The same date cannot be added twice; a date earlier than the previous report is refused.

### The workbook

| Sheet | What it holds |
|---|---|
| Dashboard | title band; five tiles (crop, harvested, remaining, harvest pace per day, estimated finish date; no date when almost nothing was harvested in the latest period); key findings in plain sentences; up to four charts, each answering one question (Excel charts, editable); a progress table of the first level |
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

The tests take 5 to 15 minutes, depending on the computer; one file (`tests/test_....py`) can be run on its own.

## More help

Step-by-step guide for analysts, with every question and message: [docs/SOP.md](docs/SOP.md).

## License

MIT. See [LICENSE](LICENSE).
