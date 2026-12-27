# Database timeouts

Use this when a service reports that the database did not answer, or that a connection timed out.

## Check that the database is reachable

Run `pg_isready -h <host> -p 5432` from the machine that runs the service. "accepting connections" means the server is up and the network path works. "no response" points to a stopped server, a firewall or a wrong host name.

## Check for too many connections

Every open connection uses one of a limited number of slots. When they run out, new requests wait and then time out.

```sql
SELECT count(*) FROM pg_stat_activity;
SHOW max_connections;
```

If the two numbers are close, look for a service that opens connections and does not close them, or a connection pool that is set too large.

## Find slow or blocked queries

A query that waits for a lock can hold up everything behind it. This lists the queries that have run the longest:

```sql
SELECT pid, now() - query_start AS running_for, wait_event_type, query
FROM pg_stat_activity
WHERE state = 'active'
ORDER BY running_for DESC;
```

A `wait_event_type` of `Lock` means that the query is waiting for another one to finish.
