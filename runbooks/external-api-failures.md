# External API failures

Use this when a call to another company's service fails, for example with HTTP status 500, 502, 503 or 504.

## Check the provider's status

A 502, 503 or 504 from the provider usually means that the problem is on their side. Look at their status page and at whether other customers report an outage before you change anything.

## Check the retries

Short failures are normal, so a request should be tried again a few times with a growing delay. Look in the log for how many retries were made and how far apart. Two tries within a few seconds will not survive an outage of a minute.

## Check for rate limits

HTTP status 429 means that too many requests were sent. Compare the number of requests per minute with the limit in the provider's documentation.

## Check the credentials

HTTP status 401 or 403 means that the provider refused the API key or token. Check whether it has expired or was changed recently.
