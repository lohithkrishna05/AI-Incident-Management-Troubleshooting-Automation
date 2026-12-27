# Missing data: KeyError, AttributeError and TypeError

Use this when Python raises `KeyError`, `AttributeError` or `TypeError` because a value that the code expects is not there.

## Find where the data comes from

The last line of the stack trace shows which key is missing. Follow it back to its source: a database row, a request from a client or a reply from another service. Log the available keys, but not their values, because they can hold personal data.

## Check for a recent change

A key that used to be there often disappears after a renamed column, a new version of an API or a changed query. Compare the time of the first error with recent releases and database migrations.

## Check how many records are affected

If only some records fail, those records are probably incomplete. Count the rows where the column is empty. If every record fails, the code and the data format no longer match.
