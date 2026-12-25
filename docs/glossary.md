# Glossary

```{glossary}
cube
  A table of the SNB data portal: one or more dimensions whose item
  combinations are the series. Table cubes have short ids (`rendoblim`,
  `devkum`), shown at the end of the portal's table URLs.

warehouse cube
  A cube of the portal's data warehouse, with an id such as
  `BSTA@SNB.JAHR_U.BIL.AKT.TOT`. Its URLs write the `@` as `.`; the client
  accepts both spellings.

dimension
  One axis of a cube, such as `D0` ("Monthly average/End of month") or `D1`
  ("Currency"). See {py:meth}`~snb.SNBClient.dimensions`.

item
  One value of a dimension, such as `EUR1`. Items may sit in groups
  ("Europe"); the group names prefix the item's label.

dimSel
  The portal's item filter, `D0(M0),D1(EUR1,USD1)`. Pass it, or a mapping, as
  `dim_sel`; the client adds every item of the dimensions you leave out. See
  {py:func}`~snb.dim_sel_text`.

series key
  The tidy `series_key`: one item id per dimension, joined by `.`
  (`M0.EUR1`).

publication stamp
  A cube's `publicSinceDate` from `/lastUpdate`; it changes when the SNB
  republishes the cube. See {py:meth}`~snb.SNBClient.last_update`.

scale
  The power of ten a warehouse series' values are sent in: `3` for thousands,
  `6` for millions. The client applies it, so values are in the unit shown.
```
