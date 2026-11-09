"""Idempotent index creation, accepting equivalent existing index names."""
async def ensure_index(collection, keys, **options):
    wanted = [(keys, 1)] if isinstance(keys, str) else list(keys)
    wanted = [tuple(pair) for pair in wanted]
    async def existing():
        for name, spec in (await collection.index_information()).items():
            if [tuple(pair) for pair in spec["key"]] != wanted:
                continue
            for option in ("unique", "expireAfterSeconds", "partialFilterExpression"):
                default = False if option == "unique" else None
                if spec.get(option, default) != options.get(option, default):
                    raise RuntimeError(f"Required {option} differs on {collection.name}/{name}; explicit index migration required")
            return name
        return None
    found = await existing()
    if found:
        return found
    options.pop("background", None)
    try:
        return await collection.create_index(wanted, **options)
    except Exception:
        found = await existing()  # another process may have created the equivalent index
        if found:
            return found
        raise
