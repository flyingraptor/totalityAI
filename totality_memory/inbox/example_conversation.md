**Human:** We need to finalise the caching strategy for the API.

**Assistant:** Given the read-heavy workload, I'd recommend Redis over Memcached.
Redis gives you persistence, pub/sub, and richer data structures.

**Human:** Agreed. We decided to use Redis for all API caching with a 1-hour default TTL.

**Assistant:** Good. A couple of things to be aware of:
- Risk: Redis memory can grow unexpectedly with poor eviction policy — we should set `maxmemory-policy allkeys-lru`.
- Risk: Single Redis instance is a SPOF. Consider Redis Sentinel or Cluster for production.

**Human:** Action item - I will set up Redis Sentinel configuration this sprint.
Open question: do we need separate Redis instances for cache vs. session storage?

**Assistant:** That's worth deciding early. Separation gives better isolation and easier scaling,
but adds operational complexity. I'd suggest starting with one instance and splitting later.

**Human:** Makes sense. We should also consider what happens if Redis goes down — graceful degradation.
Idea: we could fall back to in-process LRU cache as a last resort.
