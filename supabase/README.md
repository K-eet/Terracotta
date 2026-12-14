# Supabase integration

Supabase is not a supported storage backend. There are no migrations,
row-level policies, authentication setup, or deployment instructions here.
`api.repository.SupabaseRepository` is an unused stub whose methods raise
`NotImplementedError`. Local development uses SQLite and does not need
Supabase credentials or sign-in.
