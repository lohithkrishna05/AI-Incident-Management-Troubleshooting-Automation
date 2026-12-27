# Disk full

Use this when a log shows `No space left on device` or `OSError: [Errno 28]`.

## Find what is using the space

Run `df -h` to see which disk is full, then `du -xh --max-depth=1 / | sort -h` to find the largest folders. Old log files, backups and temporary files are the usual reason.

## Check for deleted files that are still open

A deleted file keeps its space until the program that has it open is restarted. Run `lsof +L1` to list such files.
