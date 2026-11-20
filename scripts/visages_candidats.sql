-- Table des empreintes de visage des candidats qui ont ACCEPTÉ d'être reconnus.
-- À exécuter une fois dans Supabase → SQL Editor.
--
-- RGPD (art. 9, biométrie servant à identifier) : consentement explicite et
-- facultatif (consent_at), durée de conservation définie (effacement auto après
-- 12 mois sans visite, géré par agent/visages.py), retrait à la demande
-- (« oubliez mon visage » → ligne supprimée). Aucune photo : seulement l'empreinte
-- numérique (512 nombres) calculée par la reconnaissance faciale.

create table if not exists public.visages_candidats (
    id              uuid primary key default gen_random_uuid(),
    prenom          text not null,
    nom             text not null,
    interimaire_id  bigint,                 -- interim_contact_information.id si le dossier est connu
    embedding       real[] not null,        -- empreinte du visage (512 valeurs, normalisée)
    consent_at      timestamptz not null default now(),   -- trace du consentement oral
    last_seen_at    timestamptz not null default now(),   -- dernière visite (base de l'expiration)
    created_at      timestamptz not null default now()
);

-- Accès réservé à la clé service du robot (aucun accès public).
alter table public.visages_candidats enable row level security;
