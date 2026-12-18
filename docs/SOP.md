# SOP: Harvest monitoring tools

## 1. In short
1. Tool 1 (`preprocess_classified.py`) reads a classified raster (1 = cane) and L1. It makes cane polygons (81).
2. You check and edit these polygons in QGIS.
3. Tool 2 (`postprocess_remaining.py`) makes the final layer: 81 Remaining cane, 82 Harvested. It checks 81 + 82 = L1 area.

Order: raster + L1 -> TOOL 1 -> check in QGIS -> TOOL 2 -> 81 and 82 polygons
4. Tool 3 (`harvest_stats_excel.py`) makes an Excel workbook of areas per boundary unit from one report (part 11).

## 2. Set up once
1. Install Python 3.10 or newer from python.org. Tick "Add Python to PATH".
2. Open "Command Prompt". Run this one command:
```
pip install numpy rasterio shapely pyogrio pyproj openpyxl
```
3. Optional: `pip install psutil`.
4. Test it (you must see a version number, no error):
```
python -c "import numpy, rasterio, shapely, pyogrio, pyproj, openpyxl; print(shapely.__version__)"
```
5. Put ALL .py files in the SAME folder, for example `C:\tools`. Tools 2 and 3 need Tool 1 next to them.
## 3. Before every run
- [ ] Close heavy programs (QGIS projects, many browser tabs). The tool uses almost all free memory.
- [ ] Do not start other heavy work during the run. Charger on. Sleep off.
- [ ] Free disk space on the output drive.
- [ ] The output file is not open in QGIS or ArcMap.

## 4. Tool 1 - make remaining cane
```
cd C:\tools
python preprocess_classified.py
```

Enter keeps the value in [brackets]. Paste paths in any style.
| Question as printed | What you type | Enter gives |
|---|---|---|
| `1) Classified raster (.tif):` | `C:\work\report1\classified.tif` | nothing (first run) |
| `2) L1 layer (.shp / .gpkg / .geojson):` | `D:\data\L1.shp` | nothing (first run) |
| `   Which layer is the L1 [1]:` (only for a .gpkg with several layers) | a number from the list | the first polygon layer |
| `3) Output folder [C:\work\report1]:` | a folder, or a full file path | the raster folder |
| `   Output name [classified_remaining_cane]:` | a name, no extension | raster name + `_remaining_cane` |
| `   Save as:  1) Shapefile (.shp)   2) GeoPackage (.gpkg)   3) GeoJSON (.geojson)  [1]:` | `2` for a very big result | 1 (shapefile) |
| `4) Apply the majority filter? [Y/n]:` | `n` = no filter | yes |
| `   Number of neighbours (4 or 8) [4]:` | `8` | 4 |
| `   Choose number, zone (e.g. 47N) or EPSG code [1]:` | a number, `47N` or `32647` | the suggested zone |
| `6) Unit for areas:` ... `Choose a number or type the name [1]:` | `2`, `hectares`, `ha`, `rai`, `m2`, `km2` | 1 (acres) |
| `7) Remove slivers? [Y/n]:` | `n` = keep all | yes |
| `   Minimum area in acres [0.2]:` | e.g. `0.5` (a big value asks `Use it? [y/N]`) | 0.2 acres |
| `Start? [Y = start, e = edit the answers, c = cancel]:` | `e` (or `n`) = all the questions again, your answers as the defaults; `c` = cancel | start |

Notes:
- A full file path at the folder question works.
- A bad name asks again: `A file name cannot contain : ? (Windows rule). Spaces, - _ ( ) [ ] are fine.`
- Majority filter = smooths the raster. Slivers = tiny polygons (noise).
- Unit: the list is `1) Acres  2) Hectares  3) Rai (Thailand)  4) Square metres  5) Square kilometres`.
  A spelling mistake asks first: `Did you mean Hectares? [Y/n]:`. Other units show the same size as 0.2 acres:
  `   Minimum area in rai [0.506 = 0.2 acres]:`. The number you type is in your unit.
- Projection: the tool lists every UTM zone the raster touches. Number 1 = centre zone. Areas use the ONE zone you pick.
  On a later run you may see `Enter keeps your earlier choice: UTM 47N (EPSG:32647)`. Enter keeps that zone.
- A non-UTM choice (e.g. 3857) asks `Use WGS 84 / Pseudo-Mercator anyway? [y/N]:`. Press Enter (no).
- A far zone asks `UTM zone 36 is 11 zones away from the data centre (zone 47); areas get less accurate far from the zone centre.` Press Enter (no).
- If the output exists: `report2.shp was made by an earlier run of this tool. Replace it? [Y/n]:`.
Read the summary (`Your answers:`) before you press Enter at `Start?`. Something wrong: type `e`, the
questions come again with your answers in `[ ]`; Enter keeps an answer, typing replaces it.

While it runs you see `Machine: ...` and `Plan: ...` lines (processes x threads = tiles done at the same time;
`kept free` = memory left for Windows; `memory mode: desktop` = normal PC).

What you get at the end (shortened, real run):
```
==================================== RESULT ====================================
Remaining cane polygons written :     28,246
Total area                      : 28,731.028 acres

How the result was reached          Polygons       Acres  % of area
  Cane pieces inside L1               42,656  30,069.735      100.0
  Removed: slivers below 0.2 acres    14,364   1,338.707        4.5
  Removed: numerical noise                46       0.000        0.0
  Written to the output               28,246  28,731.028       95.5

Geometry check (the saved file was read back, 0.6 s)
  Single polygons                     28,246          OK
  Invalid (GEOS rules)                     0          OK
  Overlapping pairs                        0          OK
  Repaired before saving                   0
```

- `Written to the output` = what is in your file. Write these numbers in your report.
- `% of area` = share of the first row. Removed + written = 100 % (rounding can give 99.9 or 100.1).
- Big results may add: `Note: adding up the area_ac column of the file gives 28,731.001 acres (each polygon is rounded to 3 decimals).` This is rounding.
- Geometry check: the tool reads the saved file again. Every row must say `OK`. `CHECK` comes with a `WARNING:` line. Send a screenshot.
- Fields: `predicted` (81) and ONE area field: `area_ac` (acres), `area_ha`, `area_rai`, `area_m2` or `area_km2`. Coordinate system: WGS 84.
## 5. Check in QGIS
1. Open the Tool 1 file in QGIS with the raster or an image.
2. Edit by hand if needed. Save the layer as a file. Close it in QGIS.

## 6. Tool 2 - remaining cane and harvested
```
python postprocess_remaining.py
```

| Question as printed | What you type | Enter gives |
|---|---|---|
| `1) Checked remaining-cane layer (FINAL, .shp / .gpkg / .geojson):` | your checked file | nothing (first run) |
| `2) L1 layer (.shp / .gpkg / .geojson):` | the same L1 as in Tool 1 | nothing (first run) |
| `3) Output folder [...]:` | a folder, or a full file path | the checked file folder |
| `   Output name [checked_harvest_final]:` | a name, no extension | checked name + `_harvest_final` |
| `   Save as: ... 3) GeoJSON (.geojson)  [1]:` | `2` = GeoPackage, `3` = GeoJSON | 1 (shapefile) |
| `4) Projection used to calculate areas ...` | as in Tool 1 | the suggested zone |
| `5) Unit for areas:` ... `Choose a number or type the name [1]:` | as in Tool 1 | 1 (acres) |
| `6) Turn small harvested pieces that touch remaining cane into remaining cane? [Y/n]:` | `n` = keep all as 82 | yes |
| `   Largest piece size in hectares (pieces <= this size change) [0.081 = 0.2 acres]:` | e.g. `0.2` | 0.2 acres |
| `7) Previous report: ...` then `   Previous report result (.shp / .gpkg / .geojson, or none) [none]:` | report 1: `none`; report 2, 3 ...: the file Tool 2 wrote for the report before | a new report: the result of your last run (the line `Enter = ...` names it); else none |
| `Start? [Y = start, e = edit the answers, c = cancel]:` | `e` (or `n`) = all the questions again, your answers as the defaults; `c` = cancel | start |

Tool 2 always writes both classes (81 and 82).

**Report 2, 3 ...: always give the previous report at question 7.** Reports are cumulative: what was harvested
(82) stays harvested. Without the previous report, a small harvested piece of the report before can become
remaining cane again (the sliver rule), and the statistics show a negative harvest. With it, every part of this
run's remaining cane that was 82 in the previous report becomes 82 again. 81 + 82 still equals L1.
A wrong 82 in the previous report is carried forward: correct it in the previous report's file first.

Use the same L1, zone and unit as in Tool 1. The end of the run (shortened, real run):

```
==================================== RESULT ====================================
Class                        Polygons       Acres  % of area
  81  Remaining cane           28,208  31,260.373       77.5
  82  Harvested                19,073   9,084.749       22.5
  Total (81 + 82)              47,281  40,345.122      100.0

Area check (remaining + harvested must equal L1)
  L1 area                              40,345.122
  Difference                                0.000  (0.0000 %)  OK

Small harvested pieces (rule: 0.2 acres or smaller AND touching remaining cane)
  Changed to remaining cane   175,644   2,529.345  (6.3 % of L1)
```

- Area check must say `OK`. If it says `CHECK`, a `WARNING: 81 + 82 differs from the area of L1 ...` line follows. Send a screenshot.
- Small harvested pieces: small 82 pieces that touch 81 become 81. The row shows how many, and their share of L1.
- Previous report (report 2, 3 ... only): the section `Previous report (its harvested area stays harvested)` shows
  the harvested area of the previous report on this L1, and in the row `Remaining in this run, made harvested` how much of it
  came out as remaining cane in this run and is harvested (82) again. `Settings used` names the previous file.
- The `Geometry check` section is the same as in Tool 1.

## 7. Run again
Start the same tool. You see `A previous run was found:` and the old answers.
The first line says which folder the memory belongs to. Each folder with its own copy of the scripts has its own memory.
Then: `Continue the last run with these settings? [Y/n]:`
| You want to ... | Do this | What happens |
|---|---|---|
| Continue after a stop, power cut or Ctrl+C | Enter at `Continue ...` | Finished work is reused: `resuming: 722 of 2209 tiles already done` |
| Same settings, run was finished | Enter at `Continue ...` | `The output ... was already up to date for these settings; nothing was written again.` |
| Change only sliver size, projection, unit or format | `n`, then Enter on all, change one value | Only the last step runs, in seconds: `Setting changed: unit (acres -> hectares). Only the last step runs again.` |
| Add or change the previous report (Tool 2) | `n`, then Enter on all, change question 7 | `A previous report is now used. Only the previous-report step and the writing run again.` |
| Change only the output name | `n`, then type the new name | `Reusing saved work from <folder>` |
| Change the filter (Tool 1) | `n`, then change the filter answer | `Setting changed: number of neighbours (4 -> 8). Tiles must be recomputed.` then `Discard them and recompute? [Y/n]:` Enter = yes |
| Raster, L1 or checked file changed | Run again | `The file ... was modified since the last run (...). Tiles must be recomputed.` (Tool 2: `Inputs changed since the saved overlay: ...`) |
| Tool file is newer | Run again | `This work folder was made by an older version of the tool; its saved tiles cannot be reused.` |
| Start completely fresh | Delete the `<output name>_work` folder, then run | Everything is computed again |
After `n`, every question shows your old answer in [brackets].

## 8. Messages
| Message (short) | Meaning | Do this |
|---|---|---|
| `File not found: nofile.tif. Paste the full path of the raster.` | Wrong path | Paste the right path |
| `A file name cannot contain ...` | Bad character in the name | Type the name again |
| `The L1 layer has no coordinate system (.prj missing).` | L1 has no .prj | Fix it in QGIS. Answer `y` only if sure. Enter stops the run |
| `Please answer y or n.` / `Not understood. Type a list number, a zone like 47N, or an EPSG code like 32647.` / `Type a number, e.g. 0.2.` / `Type a number from 1 to 5 or a unit name, e.g. acres, hectares, rai.` | Wrong answer | Answer again |
| `The L1 layer must be a vector file. Use a Shapefile (.shp), a GeoPackage (.gpkg) or a GeoJSON file (.geojson / .json).` | Wrong file type | Paste a .shp, .gpkg or .geojson file |
| `NOTE: L1: 595 invalid polygons repaired.` | The layer had broken shapes; the tool fixed or skipped them | Nothing. Fix the layer in QGIS if the counts are big |
| `WARNING: the saved file has geometry problems the tool could not repair: ...` | Rare. The file is saved anyway | Send a screenshot |
| `ERROR: preprocess_classified.py was not found. Put preprocess_classified.py in the same folder as this file.` | Tool 2 is alone in its folder | Put both .py files together |
| `ERROR: python package 'rasterio' is missing. Install it with: pip install rasterio ...` | Package missing | Run the pip command |
| `ERROR: the output X is open in another program (...)` | File open in QGIS/ArcMap | Close it, or use another name |
| `not enough disk space next to the output: ...` | Disk is full | Press Enter at `Choose another output path?` and pick another drive |
| `tile ... does not fit in memory even when split; ...` | Not enough memory | Close programs. Run again |
| `ERROR: the previous report ... has no field 'predicted' ...` | Question 7 got a file that is not a Tool 2 result | Give the file Tool 2 wrote for the report before |
| `ERROR: the output ... would replace the previous report.` | The new output has the same name as the previous report | Choose another output name |
| `ERROR: the previous report and the L1 layer do not cover the same place ...` | The previous report is of another area | Give the previous report of this area |
| `WARNING: no harvested polygon of the previous report lies on this L1 ...` | The previous report does not overlap this L1 | Check it is the right file |
| `Other classes of the previous report are not used (class: polygons - 232: 586, ...)` | Cloud or no-data polygons in the previous report | Nothing: only 82 counts as harvested |

## 9. Good to know
- Saved work: the folder `<output name>_work` sits next to each output (size is in the RESULT). Delete it when no run is active; `--clean` does it for you.
- Working on many areas? Make one folder per area and copy both .py files into each. Each folder remembers its own last run.
- The last-run memory is in the hidden folder `.harvest_tools` next to the scripts. If that folder cannot be written, your home folder is used and a NOTE tells you.
- Tool 1 saves a copy of the prepared L1 in your home folder (shared by all areas): `.preprocess_classified\l1_prepared` (max 2 GB, safe to delete).
- Areas are calculated in ONE UTM zone, the one you choose. Use the same zone for every report.
- Units: 1 acre = 4,046.85642 m2, 1 hectare = 10,000 m2, 1 rai = 1,600 m2. Pick one unit and keep it for every report.
- Formats: in and out, .shp, .gpkg and .geojson all work. A .geojson is about 2.5 times bigger than a .shp. A shapefile cannot be bigger than 2 GB: use GeoPackage for very big results.
- To copy the old workflow: answer `n` to the filter and `n` to slivers in Tool 1, then use the 0.2 acre rule in Tool 2 (the default).
  Areas the analyst added by hand come only from your QGIS check.
- The result does not depend on the computer: every machine gives the same polygons and acres.
- Limits: the 8-neighbour filter and the outer row of the raster are not checked against ArcMap. With under about 2 GB free memory, the tool may use a little more than planned.
- If something goes wrong, send a screenshot of the whole window.
## 10. Without questions
```
python preprocess_classified.py --raster C:\work\report1\classified.tif --l1 D:\data\L1.shp --out C:\work\report1\remaining_cane.shp --min-acres 0.2 --utm 47N --neighbors 4
python postprocess_remaining.py --final C:\work\report1\checked.shp --l1 D:\data\L1.shp --out C:\work\report1\final.shp --sliver-acres 0.2 --utm 47N
python postprocess_remaining.py --final C:\work\report1\checked.gpkg --l1 D:\data\L1.gpkg --l1-layer fields --out C:\work\report1\final.geojson --unit rai --utm 47N
python postprocess_remaining.py --final C:\work\report2\checked.shp --l1 D:\data\L1.shp --out C:\work\report2\final.shp --utm 47N --previous C:\work\report1\final.shp
```
The last line is report 2: `--previous` is the result of report 1 (`--previous-layer NAME` for a GeoPackage with several layers).
`--min-acres` / `--sliver-acres` are always acres. `--min-area` / `--sliver-area` are in the `--unit`. Exit code 3 = the geometry check found a problem.

## 11. Tool 3 - statistics workbook

**Second and later reports of a season: the short way.** The tool remembers its last run per script folder.
When that run finished and its workbook is still there, it shows the season (workbook, reports so far, boundary,
levels, projection, unit) and asks `Add the next report to this season? [Y/n]`. Press Enter and it asks only:

| Question | What you type | Enter gives |
|---|---|---|
| `1) Harvest report layer of the new date` | the new report | - |
| `2) Report date` | - | the date in the file name |
| `   Name for class ...` (only for a class other than 81 and 82) | a name | the code, or the name used before |
| `3) Output folder` and `Output name` | - | next to the report, `<report name>_stats` |
| `4) Language of the workbook: 1) English   2) Thai   3) Both ...` | `1`, `2` or `3` | the language of the previous workbook (`3` when the last run made both) |

Everything else comes from the previous workbook. The tool never asks what has only one possible answer: with
two fields and two levels it takes the field that is left for level 2 and asks only its title; and when the levels
are typed from many values to few it offers the right order. Type `n` to answer all the questions again (new season, other
boundary). Keep one copy of the scripts per mill folder: each copy remembers its own season.
```
python harvest_stats_excel.py
```

| Question as printed | What you type | Enter gives |
|---|---|---|
| `1) Boundary layer (.shp / .gpkg / .geojson; several files, one per level, or a folder also work):` | your boundary file; or one file per level separated by `;` (drag-and-drop works); or the folder that holds them | the last one |
| `   This layer looks like a field survey (1,250 fields, id: mill_name + field_id).` then `   Make the field-wise workbook, one row per field? [Y/n]:` (only for a field survey given here: 200 or more polygons, median under 0.5 km2) | Enter = one row per field (levels = the field id; the same file makes the `Field data` sheet, question 5b is skipped); `n` = the level questions below | yes |
| (the tool lists the fields: `1) name_2 (8 values, e.g. ..., ...)`) | - | - |
| `2) How many levels do you want statistics for? [1]:` (a level is a column whose values make the rows, e.g. province, district; not every column) | e.g. `2` (more than 6 is asked again) | 1 |
| `   Field for level 1 (the largest areas):` | a list number or a field name | the last one |
| `   Column title for this level [name_2]:` | a nicer title, e.g. `Area` | the field name |
| `   Field for level 2 (inside level 1):` | a list number or a field name | the last one |
| `3) Harvest report layer of this date (.shp / .gpkg / .geojson):` | the report | the last one |
| `   Class field:` (only when there is no `predicted`) | a list number or a field name | - |
| `4) Report date (YYYY-MM-DD or DD-MM-YYYY) [2026-01-12]:` | Enter, or the date | the date in the file name |
| `5) Workbook of the previous report (Enter = this is the first report):` | the workbook of the report before | first report |
| `5) Workbook of the previous report (type 0 if this is the first report) [...]:` | Enter = the last workbook; `0` = first report | the last workbook |
| `5b) Field survey layer for a field-wise sheet (Enter = none):` | the field survey file, for the sheet `Field data` | none |
| `   Field id column: field_id` (or `Field id columns: mill_name + field_id`; when not clear, `Column with the field id:`) | a list number or a column name; two of them (e.g. `3,7`) when the id starts again in each mill or group; `0` = each polygon is one field | - |
| `   Columns carried into the sheet (16): ...` then `Enter = keep these, or type the names to leave out` | Enter, or names separated by commas | keep all |
| `   Name for class 282 [282]:` (only when the report holds a class other than 81 and 82) | a name, e.g. `Cloud` | the code (or the name used before) |
| `6) Projection ...` and `Unit for areas:` | as in Tools 1 and 2 | the previous workbook's (must stay the same) |
| `7) Output folder [...]:` / `   Output name (saved as .xlsx) [...]:` | a folder / a name | report folder / report name + `_stats` |
| `8) Language of the workbook: 1) English   2) Thai   3) Both ...` | `1` = English, `2` = Thai, `3` = both (two files) | the previous workbook's language, else English (`3` when the last run made both) |
| `Start? [Y = start, e = edit the answers, c = cancel]:` | `e` (or `n`) = all the questions again, your answers as the defaults; `c` = cancel | start |

**One file per level (no join in QGIS needed).** If your levels are separate files (e.g. region 1 polygon,
province 7, district 57, subdistrict 326), give all of them at question 1, or their folder. The tool does not ask
how many levels or which field; it shows one summary:

```
   Levels found: Region (1 polygon) > Province (7) > District (57) > Subdistrict (326)
   Files used: region.shp (field Region); province.shp (field Province); ...
   Skipped: report_2026-01-12.shp (the harvest report)
   Every unit lies inside one bigger unit.
   Is this right? [Y = yes, e = change]:
```

| Line | Meaning |
|---|---|
| `Levels found` | largest level first (the file with the fewest polygons), with the number of polygons |
| `Files used` | the file of each level and the field that holds the names |
| `Skipped` | files in the folder that are not a boundary, and why |
| `Every unit lies inside one bigger unit.` | all good. Otherwise it counts the units that cross two bigger units, or have none (`(no value)`) |

Check the order and the fields. Enter = go on. `e` = change: type the order of the files by their numbers, largest
first (leave a number out to leave that file out), then the field of each file and the column titles.
If a file has several name-like fields, the tool asks once: `Field with the unit names in <file>`.
The joined layer is saved next to the workbook as `<output name>_boundary_levels.gpkg`; open it in QGIS to check,
and the next report uses it without questions.

Next report: run Tool 3 again with the new report and give the workbook of the report before at question 5.
The new workbook holds all reports so far. Keep the same boundary fields, unit and projection all season.

What the workbook holds:

| Sheet | What it holds |
|---|---|
| Dashboard | key numbers in tiles (with harvest pace and an estimated finish date), key findings as text, charts, a progress table |
| Stats | one row per unit; `Crop Harvested on DD-MM-YYYY` = harvested in that period only; `Totals` row |
| Pivot | pivot table: one row per unit, columns = total crop, harvested in each period, total harvested and total remaining (the % are on `Stats`) |
| Field data | only with a field survey (question 5b): one row per field id, see below |
| Chart data (hidden) | the numbers of the charts |

In Thai the sheets are named ภาพรวม, สถิติ, ข้อมูลแปลง, ตารางสรุป Pivot, ข้อมูลกราฟ. All areas are shown with 2
decimals, km2 with 6 (the cells keep the exact value; flag `--decimals 3` for 3). Total harvested, total remaining, the %
columns and the `Totals` row are Excel formulas: change a period value and they follow. The `Totals` row adds up
only the rows a filter shows.

**English and Thai together.** Answer `3` at the language question (flag `--language both`). One run writes two
files with the same numbers: `<name>_en.xlsx` (to check) and `<name>_th.xlsx` (for the client). A name that already
ends with `_en` or `_th` is not doubled. On Linux the two are written at the same time; on other systems one
after the other. For the next report give either file as the previous workbook; both files
are made again.

**Field-wise workbook only (no administrative units).** Give the field survey at question 1 and press Enter at
`Make the field-wise workbook, one row per field?`. Flags: `--boundary survey.shp --fields survey.shp` (no
`--levels`): the levels are then the field id.

**Field id.** The tool takes a column named like an id (e.g. `field_id`) only when it really tells the fields
apart: an id drawn as several polygons must be one field (polygons within 200 m of each other, same attributes).
When at least 5 ids and more than 20 % of the ids drawn as several polygons fail this (e.g. `field_id` starts again
at 1 in each mill), the tool uses two columns together: the id plus a group column with few values (e.g.
`mill_name` + `field_id`). The sheet then shows both columns. Flags: `--field-id field_id` or
`--field-id mill_name,field_id`.

**Field data sheet.** Give the field survey at question 5b (flags: `--fields survey.shp`). Each field id is one row:
its id, its survey columns (zone, variety, planting date, ...), the boundary units it lies in (when the boundary is
another layer), its survey area, the crop mapped in it, the same per-report columns as `Stats`, `Total Harvested Crop`, `Total Remaining Crop` and their %,
and three more columns:

| Column | Rule |
|---|---|
| `Harvest Status` | P = harvested % rounded to a whole percent. No crop = `No Sugarcane Detected`; P = 0 `Not Harvested`; 1 to 99 `Being Harvested`; 100 `Harvested` |
| `Harvest Start Date` | the first report from which P stays at 1 or more |
| `Harvest Completion Date` | the first report from which P stays at 100 |

Every survey field is a row, also fields without crop. Crop outside every field is the row
`(outside the field survey)`: this is normal (the map finds cane the survey misses). The next reports use the same
layer, id and columns without questions. Check `Field data check` in the result: it must say `OK`.

- 81 + other codes = remaining, 82 = harvested.
- A later report may be **cumulative** (made on the whole crop area; its 82 = everything harvested so far) or
  **incremental** (made on the cane that was remaining in the report before; its 82 = only the new harvest).
  The tool sees which one it is from the area, shows the numbers and asks `Is that right?`. Press Enter when the
  sentence describes how the report was made; type `n` when it does not.
- A code other than 81 and 82 gets its own column, e.g. `282 on 12-01-2026`. You may rename it; the next workbook keeps your title.
- You may change titles, widths and notes in the visible sheets. Do not delete sheets.

Messages:

| Message (short) | Meaning | Do this |
|---|---|---|
| `WARNING: the total crop area changed since ...` | a unit's total is different from the last report | check the report |
| `WARNING: the harvested area went DOWN ...` | a period is negative (highlighted in the sheet) | check the report |
| `WARNING: ... row(s) ... no crop in this report` / `... new in this report` | a unit disappeared or is new | check the boundary and report |
| `NOTE: boundary polygons overlap each other ...` | overlapping units; crop is counted once | fix the boundary if it matters |
| `NOTE: ... of crop lie outside every boundary polygon ...` | crop outside the units, row `(outside the boundary)` | check the boundary |
| `NOTE: boundary: ... holds 2 layers stacked one under the other ...` | the levels were put into one file under each other; the tool split and joined them | nothing; check the summary |
| `ERROR: the boundary layer does not hold the levels together ...` | stacked layers where some polygons have no name at all, so they cannot be split | fill the empty names, or give one file per level |
| `NOTE: boundary: left out ... (why)` | a file in the folder is not a boundary (the report, no polygons, ...) | nothing, if that is right |
| `NOTE: boundary: 72 ... units lie in two or more ... units: they are cut ...` | the levels cross each other; each unit is cut along the bigger unit's line, one row per piece, every name appears | nothing; open the `_boundary_levels.gpkg` to see the pieces |
| `NOTE: boundary: 1 ... unit lie in no ... unit; shown as '(no value)'` | a small unit outside every bigger unit | check the files are of the same area |
| `ERROR: the boundary files do not belong together ...` | the files cover different places, or more than 10 % of the small units lie outside a bigger level | give files of the same area, with their real coordinate system |
| `ERROR: cannot tell which field holds the unit names in ...` | flag mode: a file has several possible name fields | add `--levels`, one field per file |
| `NOTE: this report is INCREMENTAL ...` | the report covers only the cane that was remaining before; the earlier harvest is carried over | nothing, if that is how the report was made |
| `ERROR: cannot tell whether this report is cumulative or incremental ...` | its area is neither the whole crop nor the remaining cane | check the report and L1; or run with `--report-kind` |
| `ERROR: the previous workbook already contains the report of ...` | this date is in it already | give the workbook of the report before |
| `ERROR: the report date ... is earlier than the last report ...` | wrong order | add reports in date order |
| `ERROR: ... the unit must stay the same` / `projection must stay the same` / `levels must stay the same` | a setting differs from the previous workbook | use the same setting |
| `ERROR: ... this workbook was not written by this tool or its hidden data sheet was removed` | wrong file, or its hidden sheet is gone | give the workbook Tool 3 wrote |
| `ERROR: the output ... is open in another program` | the workbook is open in Excel | close it, or use another name |
| `NOTE: field survey: ... field ids are drawn as several polygons ...` | one field is several polygons; it is one row (areas summed, attributes of the largest polygon) | check the ids with different attributes, if any |
| `NOTE: the boundary layer is the field survey: one row per field ...` | the survey was given as the boundary and as the field survey; the levels are its id | nothing |
| `NOTE: field survey: ... polygon(s) ... no field id ...` | polygons without id; together one row `(no value)` | fill the ids in the survey if it matters |
| `ERROR: cannot tell which column of the field survey layer ... holds the field id` | flag mode: no clear id column, or several, and no pair of columns | add `--field-id COLUMN` or `--field-id GROUP_COLUMN,ID_COLUMN` |
| `WARNING: field survey: the id column ... probably does not identify the fields ...` | the id you gave joins polygons that look like different fields (other attributes, or far apart) into one row | give the right id, often two columns: `--field-id GROUP_COLUMN,ID_COLUMN` |
| `WARNING: the previous workbook has no field data: the sheet 'Field data' starts with this report ...` | the field survey was given in the middle of the season; earlier per-field values are unknown | nothing; for the whole season, make the workbooks again from the first report with the field survey |
| `ERROR: the previous workbook has the sheet 'Field data', made from ... but that file is not found any more` | the field survey file was moved or deleted | give it again with `--fields` (question mode asks for its new place) |
| `WARNING: the field survey layer is not the same file as for the previous report ...` | the survey was changed or replaced | check it is the right layer; fields are matched by their id |
| `WARNING: ... field id(s) of the previous workbook ... not in the field survey layer any more` | ids removed from the survey; their rows stay with the status `Not in the field survey` | check the survey |
| `ERROR: the previous workbook has no field data and this report is incremental ...` | the field sheet cannot start in the middle of a season of incremental reports | make the workbooks again from the first report with the field survey, or run without it |
| `WARNING: ... field(s) of the field survey hold(s) more crop ... than their own area` | report polygons overlap inside those fields | clean the report |

Result block: `Area check` must say `OK` (the table holds the whole report). `Rows written` = units in the table. When some units of the boundary layer have no crop in the report, the first run asks `Keep the units without crop as rows with zeros?`. Enter (yes) = every unit is a row, so the count equals the boundary layer (use this for a field survey, where the rows must match the survey). `n` = only units with crop. Units without crop are not harvested fields: no crop was mapped there. Later reports follow the choice of the first one.

Flag mode:
```
python harvest_stats_excel.py --boundary D:\data\units.shp --levels name_2,name --level-titles "Area,Unit" --report C:\work\report2.shp --previous C:\work\report1_stats.xlsx
```
One file per level, or their folder (no `--levels` needed):
```
python harvest_stats_excel.py --boundary D:\data\region.shp D:\data\province.shp D:\data\district.shp --report C:\work\report1.shp --unit rai
python harvest_stats_excel.py --boundary D:\data\levels --report C:\work\report1.shp
```
With the field survey (the id column and columns are optional; the tool finds them when it can):
```
python harvest_stats_excel.py --boundary D:\data\levels --fields D:\data\survey.shp --field-id field_id --report C:\work\report1.shp
```
Field-wise only (the survey is the boundary; the id may be two columns):
```
python harvest_stats_excel.py --boundary D:\data\survey.shp --fields D:\data\survey.shp --field-id mill_name,field_id --report C:\work\report1.shp
```
`--no-pivot` leaves the pivot table out (if Excel refuses it).
