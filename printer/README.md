# M100 Linux print queue

For an M100 shared from Windows, set `OPATEK_M100_AUTH_FILE` to the absolute host path of a Samba authentication file. Use the `username`, `password`, and `domain` fields supported by `smbclient -A`. Keep the file outside the checkout, readable only by its owner. Set `OPATEK_M100_URI` if the default `smb://sunnyvale/M100` needs a different share or host address. Keep credentials out of the URI.

When the authentication file is configured, Opa TEK converts rendered labels to monochrome M100 raster jobs at 203 DPI and submits them to its private raw CUPS queue. The backend uses the mounted authentication file. The raster supports up to 384 dots across and 559 dots in the feed direction.

A successful submission means CUPS queued the job. Verify a physical 40 × 30 mm label, including QR readability, orientation, offsets, and feed length.

Deployments without an authentication file retain the generic CUPS PDF path. Supply a compatible Linux PPD/filter for that path. A raw queue alone does not convert PDF to M100 raster data.
