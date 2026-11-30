-- Esquema de CasaQuinta. Idempotente: se aplica en cada arranque.
-- Compatible con PostgreSQL 16+ (probado contra 18 en producción vía Docker).

CREATE EXTENSION IF NOT EXISTS unaccent;

-- unaccent() no es IMMUTABLE; este envoltorio permite usarla en índices y columnas generadas.
CREATE OR REPLACE FUNCTION cq_unaccent(text) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
  AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$;

CREATE TABLE IF NOT EXISTS sources (
    id              text PRIMARY KEY,
    name            text NOT NULL,
    preset          text NOT NULL,
    base_url        text,
    enabled         boolean NOT NULL DEFAULT true,
    last_run_at     timestamptz,
    last_ok_at      timestamptz,
    last_status     text,
    last_seen       integer,
    last_new        integer,
    prev_seen       integer,
    last_error      text,
    last_duration_s real
);

CREATE TABLE IF NOT EXISTS properties (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ptype        text NOT NULL,
    comuna       text NOT NULL,
    title        text,
    description  text,
    address      text,
    bedrooms     smallint,
    bathrooms    smallint,
    m2_built     real,
    m2_total     real,
    price_uf     numeric(14,2),
    price_clp    bigint,
    lat          double precision,
    lng          double precision,
    images       text[] NOT NULL DEFAULT '{}',
    thumb        bytea,
    source_count integer NOT NULL DEFAULT 1,
    first_seen   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    active       boolean NOT NULL DEFAULT true,
    search       tsvector GENERATED ALWAYS AS (
        to_tsvector('spanish', cq_unaccent(coalesce(title, '') || ' ' || coalesce(address, '') || ' ' ||
                                coalesce(comuna, '') || ' ' || coalesce(left(description, 3000), '')))
    ) STORED
);

ALTER TABLE properties ADD COLUMN IF NOT EXISTS thumb bytea;

CREATE INDEX IF NOT EXISTS properties_active_comuna ON properties (comuna) WHERE active;
CREATE INDEX IF NOT EXISTS properties_active_price ON properties (price_uf) WHERE active;
CREATE INDEX IF NOT EXISTS properties_active_recent ON properties (first_seen DESC) WHERE active;
CREATE INDEX IF NOT EXISTS properties_search ON properties USING gin (search);

CREATE TABLE IF NOT EXISTS listings (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id      text NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    url            text NOT NULL UNIQUE,
    ext_key        text,
    title          text,
    description    text,
    address        text,
    ptype          text,
    comuna         text,
    price_value    numeric(16,2),
    price_currency text,
    price_uf       numeric(14,2),
    price_clp      bigint,
    bedrooms       smallint,
    bathrooms      smallint,
    m2_built       real,
    m2_total       real,
    lat            double precision,
    lng            double precision,
    images         text[] NOT NULL DEFAULT '{}',
    broker         text,
    first_seen     timestamptz NOT NULL DEFAULT now(),
    last_seen      timestamptz NOT NULL DEFAULT now(),
    detail_at      timestamptz,
    missed_runs    integer NOT NULL DEFAULT 0,
    active         boolean NOT NULL DEFAULT true,
    property_id    bigint REFERENCES properties (id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS listings_source ON listings (source_id);
CREATE INDEX IF NOT EXISTS listings_property ON listings (property_id);
CREATE INDEX IF NOT EXISTS listings_ext_key ON listings (ext_key) WHERE ext_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS listings_block ON listings (comuna, ptype, bedrooms, bathrooms) WHERE active;

-- URLs que resultaron no válidas (arriendo, vendida, fuera de la región…): no se re-descargan por unos días.
CREATE TABLE IF NOT EXISTS url_rejects (
    url        text PRIMARY KEY,
    source_id  text,
    reason     text,
    checked_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS uf_values (
    day        date PRIMARY KEY,
    value      numeric(10,2) NOT NULL,
    provider   text,
    fetched_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id                   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at           timestamptz NOT NULL DEFAULT now(),
    finished_at          timestamptz,
    status               text,
    uf                   numeric(10,2),
    sources_total        integer,
    sources_ok           integer,
    sources_failed       integer,
    listings_seen        integer,
    listings_new         integer,
    listings_deactivated integer,
    properties_active    integer,
    summary              jsonb
);
