import { ATTEMPT_STATUSES, type JobAttemptStatus } from "../api/types";

/**
 * The Settings page reads two backend responses field by field.
 *
 * Every value is taken by its own name and checked for the type the backend
 * declares. Nothing here walks a response's keys, so a key the backend did not
 * declare - including one added by mistake - is never read and never shown. A
 * declared field that is missing or has another type is "not reported"; it is
 * never coerced, stringified or shown raw.
 */
export type Reading<T> = { reported: true; value: T } | { reported: false };

const NOT_REPORTED: Reading<never> = { reported: false };

function reported<T>(value: T): Reading<T> {
  return { reported: true, value };
}

/** One named own property of a plain object; anything else is undefined. */
function field(source: unknown, name: string): unknown {
  if (typeof source !== "object" || source === null || Array.isArray(source)) return undefined;
  return Object.prototype.hasOwnProperty.call(source, name)
    ? (source as Record<string, unknown>)[name]
    : undefined;
}

function text(value: unknown): Reading<string> {
  return typeof value === "string" && value !== "" ? reported(value) : NOT_REPORTED;
}

function textList(value: unknown): Reading<string[]> {
  if (!Array.isArray(value)) return NOT_REPORTED;
  if (!value.every((item) => typeof item === "string" && item !== "")) return NOT_REPORTED;
  return reported([...(value as string[])]);
}

function whole(value: unknown): Reading<number> {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? reported(value)
    : NOT_REPORTED;
}

/** A whole number of seconds, or null where the setting may be left unset. */
function optionalWhole(value: unknown): Reading<number | null> {
  return value === null ? reported(null) : whole(value);
}

function flag(value: unknown): Reading<boolean> {
  return typeof value === "boolean" ? reported(value) : NOT_REPORTED;
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[]): Reading<T> {
  return typeof value === "string" && (allowed as readonly string[]).includes(value)
    ? reported(value as T)
    : NOT_REPORTED;
}

// ---- GET /info -------------------------------------------------------------

export interface PublishedSettings {
  application: { name: Reading<string>; version: Reading<string>; environment: Reading<string> };
  safety: { dryRunOnly: Reading<boolean>; liveTradingSupported: Reading<boolean> };
  marketData: {
    exchange: Reading<string>;
    symbols: Reading<string[]>;
    timeframes: Reading<string[]>;
    collectionInterval: Reading<number>;
  };
  scheduler: {
    enabled: Reading<boolean>;
    timezone: Reading<string>;
    collectionEnabled: Reading<boolean>;
    pipelineInterval: Reading<number | null>;
    reconciliationInterval: Reading<number | null>;
    misfireGrace: Reading<number>;
  };
  researchPolicy: {
    consultationsPerSpecification: Reading<number>;
    newConsultationsAllowed: Reading<boolean>;
  };
}

/** The allowlisted /info fields, each read by name (app/api/routes/health.py InfoConfig). */
export function readPublishedSettings(info: unknown): PublishedSettings {
  const config = field(info, "config");
  return {
    application: {
      name: text(field(info, "app")),
      version: text(field(info, "version")),
      environment: text(field(info, "environment")),
    },
    safety: {
      dryRunOnly: flag(field(info, "dry_run_only")),
      liveTradingSupported: flag(field(info, "live_trading_supported")),
    },
    marketData: {
      exchange: text(field(config, "exchange_id")),
      symbols: textList(field(config, "market_symbols")),
      timeframes: textList(field(config, "market_timeframes")),
      collectionInterval: whole(field(config, "collection_interval_seconds")),
    },
    scheduler: {
      enabled: flag(field(config, "scheduler_enabled")),
      timezone: text(field(config, "scheduler_timezone")),
      collectionEnabled: flag(field(config, "scheduler_collection_enabled")),
      pipelineInterval: optionalWhole(field(config, "scheduler_pipeline_interval_seconds")),
      reconciliationInterval: optionalWhole(
        field(config, "scheduler_reconciliation_interval_seconds"),
      ),
      misfireGrace: whole(field(config, "scheduler_misfire_grace_seconds")),
    },
    researchPolicy: {
      consultationsPerSpecification: whole(
        field(config, "max_test_consultations_per_specification"),
      ),
      newConsultationsAllowed: flag(field(config, "atlas_allow_new_test_consultation")),
    },
  };
}

// ---- GET /health/ready -----------------------------------------------------

const SCHEDULER_STATES = ["ok", "degraded", "disabled"] as const;
const COMPONENT_STATES = ["ok", "error", "disabled", "degraded"] as const;

export interface RecordedSchedulerActivity {
  status: Reading<(typeof SCHEDULER_STATES)[number]>;
  lastAttemptStatus: Reading<JobAttemptStatus | null>;
  lastAttemptAgeSeconds: Reading<number | null>;
}

/** Only the scheduler component's three recorded fields; its detail is not read. */
export function readRecordedSchedulerActivity(readiness: unknown): RecordedSchedulerActivity {
  const scheduler = field(field(readiness, "components"), "scheduler");
  const lastStatus = field(scheduler, "last_attempt_status");
  return {
    status: oneOf(field(scheduler, "status"), SCHEDULER_STATES),
    lastAttemptStatus: lastStatus === null ? reported(null) : oneOf(lastStatus, ATTEMPT_STATUSES),
    lastAttemptAgeSeconds: optionalWhole(field(scheduler, "last_attempt_age_seconds")),
  };
}

export interface IntegrationStates {
  telegram: Reading<(typeof COMPONENT_STATES)[number]>;
  llm: Reading<(typeof COMPONENT_STATES)[number]>;
}

/** The status word of two named components, and nothing else about them. */
export function readIntegrationStates(readiness: unknown): IntegrationStates {
  const components = field(readiness, "components");
  return {
    telegram: oneOf(field(field(components, "telegram"), "status"), COMPONENT_STATES),
    llm: oneOf(field(field(components, "llm"), "status"), COMPONENT_STATES),
  };
}

// ---- display ---------------------------------------------------------------

/** "15 min (900 s)": a whole unit when one fits, always with the backend's seconds. */
export function formatSeconds(seconds: number): string {
  if (seconds > 0 && seconds % 3600 === 0) return `${seconds / 3600} h (${seconds} s)`;
  if (seconds > 0 && seconds % 60 === 0) return `${seconds / 60} min (${seconds} s)`;
  return `${seconds} s`;
}
