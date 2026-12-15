# M100 Linux print queue

Compose runs CUPS in a private Docker service and installs Samba's `smbspool` backend. Its default queue URI is the existing `smb://sunnyvale/M100` share. The CUPS service has no published host port.

The queue starts in raw mode if `printer/M100.ppd` is absent. Raw mode is provisional: the Windows shared queue and printer need a compatible raster/command stream, so a successful CUPS submission alone does not prove a readable label. The installed Windows driver is QuYin M100; the manufacturer publishes a universal Linux driver, but its M100 profile and the SMB path still need physical validation. Do not claim printing is complete until a 40 × 30 mm test verifies dimensions, QR readability, orientation, offsets, and queue outcome.

To use a Linux PPD, place the verified `M100.ppd` and any required filter files in this directory and configure the CUPS image with those files. Do not commit vendor driver binaries or printer credentials here. If `sunnyvale` does not resolve inside Docker, set `OPATEK_M100_URI` in the local `.env` file to an SMB URI using the server's LAN IP. Any required SMB authentication must be configured locally and kept out of Git and Opa TEK backups.
