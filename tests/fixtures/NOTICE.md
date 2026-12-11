# Test fixtures

These files mimic answers of the Swiss National Bank (SNB) data portal API
(<https://data.snb.ch>). Their **structure** was copied from real answers
recorded on 2026-12-11: the field names, cube ids, dimension and item ids, item
labels and date spellings are the portal's. Their **numbers are synthetic**
(made up for the tests, such as `1.5` or `3.0E9`), and the answers are trimmed
to a few series and periods. They are not SNB data and must not be used as
such.

Why synthetic values: the SNB's copyright notice
(<https://www.snb.ch/en/srv/disclaimer_copyright>, read 2026-12-11) allows its
information and data to be saved, transmitted or used for non-commercial
purposes, with reference to the source, while this repository is MIT-licensed
and may be reused commercially. Keeping the SNB's numbers out of the
repository avoids that conflict.

The labels and ids that remain are the SNB's. Source: Swiss National Bank
(SNB), data portal, <https://data.snb.ch>.

`firewall.html` is a shortened copy of the portal firewall's error page, kept
to test its detection.
