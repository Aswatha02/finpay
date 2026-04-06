-- Initialize all databases in single PostgreSQL instance
-- This script runs automatically when postgres container starts

-- Auth schema
CREATE SCHEMA IF NOT EXISTS auth;
CREATE SCHEMA IF NOT EXISTS users;
CREATE SCHEMA IF NOT EXISTS transactions;
CREATE SCHEMA IF NOT EXISTS notifications;

-- Set search path for convenience
ALTER DATABASE finpay_main SET search_path TO public,auth,users,transactions,notifications;
