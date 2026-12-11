-- Runs once, when the data volume is first initialised.
--
-- btree_gist adds GiST support for scalar columns. The exclusion constraint on
-- charge_reservation needs it to keep two active reservations off the same charger.
CREATE EXTENSION IF NOT EXISTS btree_gist;
