# Ad sheets

One plain-text sheet for each consultant advertisement open on PennDOT's ECMS
(inspection, construction management and Turnpike ads). Made once a day by code
from the public guest copy of each ad. No AI is used. Public ad facts only.

- `ads/<agreement number>.txt`: the sheet for one ad.
- `ads/index.txt`: the ads open at the last run.
- A sheet is removed 14 days after the ad's statement-of-interest date.

ECMS is read as a guest: a few requests a day, seconds apart, read-only.
