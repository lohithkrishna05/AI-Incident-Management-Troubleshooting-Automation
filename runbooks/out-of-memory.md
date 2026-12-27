# Out of memory

Use this when Python raises `MemoryError`, or when a process disappears without a stack trace.

## Check whether the system stopped the process

Linux stops a process when the machine runs out of memory. Run `dmesg | grep -i "killed process"` to see whether that happened. A container that was stopped for this reason shows exit code 137.

## Check for unusually large input

Compare the size of the file or request being handled with a normal one. Code that reads a whole file or a full query result at once needs memory for all of it.
