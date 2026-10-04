import type { ReactNode } from "react";
import { ENDPOINTS } from "../api/paths";
import type { InfoResponse, ReadinessResponse } from "../api/types";
import { formatAge } from "../format";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { StatusBadge } from "../components/StatusBadge";
import { GLYPH, type Tone } from "../components/tone";
import { useResource, type Loader } from "../hooks/useResource";
import {
  formatSeconds,
  readIntegrationStates,
  readPublishedSettings,
  readRecordedSchedulerActivity,
  type Reading,
} from "./settingsReadings";

const loadInfo: Loader<InfoResponse> = (api, signal) => api.info(signal);
const loadReadiness: Loader<ReadinessResponse> = (api, signal) => api.readiness(signal);

/** Where a section's values come from. Shown on every section. */
const SOURCE = {
  application: "Application metadata (/info)",
  fixed: "Fixed in code",
  apiSettings: "API process settings (/info)",
  recorded: "Recorded in database (/health/ready)",
  readiness: "API process readiness report (/health/ready)",
} as const;

function Provenance({ source, children }: { source: string; children?: ReactNode }) {
  return (
    <p className="provenance">
      Source: <span className="provenance__source">{source}</span>
      {children && <span className="provenance__note">{children}</span>}
    </p>
  );
}

function Fact({ tone, children }: { tone: Tone; children: string }) {
  return (
    <span className={`badge badge--${tone}`} data-tone={tone}>
      <span aria-hidden="true" className="badge__glyph">
        {GLYPH[tone]}
      </span>
      {children}
    </span>
  );
}

/** One labelled value. A field the backend did not report in its declared form says so. */
function Setting<T>({
  label,
  reading,
  children,
}: {
  label: string;
  reading: Reading<T>;
  children: (value: T) => ReactNode;
}) {
  return (
    <div className="kv">
      <dt className="kv__label">{label}</dt>
      <dd>
        {reading.reported ? (
          children(reading.value)
        ) : (
          <span className="muted">Not reported</span>
        )}
      </dd>
    </div>
  );
}

function Plain({ children }: { children: string }) {
  return <span className="setting-value">{children}</span>;
}

function ValueList({ values }: { values: string[] }) {
  if (values.length === 0) return <span className="muted">None</span>;
  return (
    <ul className="value-list">
      {values.map((value, index) => (
        <li key={`${index}-${value}`} className="setting-value">
          {value}
        </li>
      ))}
    </ul>
  );
}

const enabled = (value: boolean) => <Plain>{value ? "Enabled" : "Disabled"}</Plain>;
const yesNo = (value: boolean) => <Plain>{value ? "Yes" : "No"}</Plain>;
const seconds = (value: number) => <Plain>{formatSeconds(value)}</Plain>;
const optionalSeconds = (value: number | null) =>
  value === null ? <span className="muted">Not configured</span> : seconds(value);

/** The /info sections, each read field by field. Not a component: one value per panel. */
function infoSections(info: InfoResponse) {
  const settings = readPublishedSettings(info);
  const { application, safety, marketData, scheduler, researchPolicy } = settings;
  return {
    application: (
      <>
        <Provenance source={SOURCE.application} />
        <dl className="kv-list kv-list--settings">
          <Setting label="Application name" reading={application.name}>
            {(value) => <Plain>{value}</Plain>}
          </Setting>
          <Setting label="Version" reading={application.version}>
            {(value) => <Plain>{value}</Plain>}
          </Setting>
          <Setting label="Environment" reading={application.environment}>
            {(value) => <Plain>{value}</Plain>}
          </Setting>
        </dl>
      </>
    ),
    safety: (
      <>
        <Provenance source={SOURCE.fixed} />
        <dl className="kv-list kv-list--settings">
          <Setting label="Dry-run only" reading={safety.dryRunOnly}>
            {(value) => <Fact tone={value ? "ok" : "fail"}>{value ? "On" : "Off"}</Fact>}
          </Setting>
          <Setting label="Live trading supported" reading={safety.liveTradingSupported}>
            {(value) => <Fact tone={value ? "fail" : "ok"}>{value ? "Yes" : "No"}</Fact>}
          </Setting>
        </dl>
      </>
    ),
    marketData: (
      <>
        <Provenance source={SOURCE.apiSettings}>
          The scheduler process may be configured differently.
        </Provenance>
        <dl className="kv-list kv-list--settings">
          <Setting label="Exchange" reading={marketData.exchange}>
            {(value) => <Plain>{value}</Plain>}
          </Setting>
          <Setting label="Symbols" reading={marketData.symbols}>
            {(values) => <ValueList values={values} />}
          </Setting>
          <Setting label="Timeframes" reading={marketData.timeframes}>
            {(values) => <ValueList values={values} />}
          </Setting>
          <Setting label="Collection interval" reading={marketData.collectionInterval}>
            {seconds}
          </Setting>
        </dl>
      </>
    ),
    scheduler: (
      <>
        <Provenance source={SOURCE.apiSettings}>
          This does not prove the scheduler process is currently running.
        </Provenance>
        <dl className="kv-list kv-list--settings">
          <Setting label="Scheduler" reading={scheduler.enabled}>
            {enabled}
          </Setting>
          <Setting label="Timezone" reading={scheduler.timezone}>
            {(value) => <Plain>{value}</Plain>}
          </Setting>
          <Setting label="Market data collection" reading={scheduler.collectionEnabled}>
            {enabled}
          </Setting>
          <Setting label="Pipeline interval" reading={scheduler.pipelineInterval}>
            {optionalSeconds}
          </Setting>
          <Setting label="Reconciliation interval" reading={scheduler.reconciliationInterval}>
            {optionalSeconds}
          </Setting>
          <Setting label="Misfire grace period" reading={scheduler.misfireGrace}>
            {seconds}
          </Setting>
        </dl>
      </>
    ),
    researchPolicy: (
      <>
        <Provenance source={SOURCE.apiSettings} />
        <dl className="kv-list kv-list--settings">
          <Setting
            label="Held-out TEST consultations per specification"
            reading={researchPolicy.consultationsPerSpecification}
          >
            {(value) => <Plain>{String(value)}</Plain>}
          </Setting>
          <Setting
            label="New TEST consultations allowed for scheduled runs"
            reading={researchPolicy.newConsultationsAllowed}
          >
            {yesNo}
          </Setting>
        </dl>
      </>
    ),
  };
}

function RecordedActivity({ readiness }: { readiness: ReadinessResponse }) {
  const activity = readRecordedSchedulerActivity(readiness);
  return (
    <>
      <Provenance source={SOURCE.recorded}>
        Read from recorded job attempts, independently of the API process settings.
      </Provenance>
      <dl className="kv-list kv-list--settings">
        <Setting label="Recorded status" reading={activity.status}>
          {(value) => <StatusBadge status={value} />}
        </Setting>
        <Setting label="Last attempt" reading={activity.lastAttemptStatus}>
          {(value) =>
            value === null ? (
              <span className="muted">No attempt recorded</span>
            ) : (
              <StatusBadge status={value} />
            )
          }
        </Setting>
        <Setting label="Last attempt started" reading={activity.lastAttemptAgeSeconds}>
          {(value) =>
            value === null ? (
              <span className="muted">No attempt recorded</span>
            ) : (
              <Plain>{formatAge(value)}</Plain>
            )
          }
        </Setting>
      </dl>
    </>
  );
}

function Integrations({ readiness }: { readiness: ReadinessResponse }) {
  const states = readIntegrationStates(readiness);
  return (
    <>
      <Provenance source={SOURCE.readiness}>Status only.</Provenance>
      <dl className="kv-list kv-list--settings">
        <Setting label="Telegram" reading={states.telegram}>
          {(value) => <StatusBadge status={value} />}
        </Setting>
        <Setting label="LLM" reading={states.llm}>
          {(value) => <StatusBadge status={value} />}
        </Setting>
      </dl>
    </>
  );
}

export function SettingsPage() {
  const [info, reloadInfo] = useResource(loadInfo);
  const [readiness, reloadReadiness] = useResource(loadReadiness);

  const infoSection = (
    what: string,
    pick: (sections: ReturnType<typeof infoSections>) => ReactNode,
  ) => (
    <ResourceView resource={info} what={what} onRetry={reloadInfo}>
      {(data) => pick(infoSections(data))}
    </ResourceView>
  );

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Settings</h1>
        <p className="page__lede">
          Read-only. Each section names where its values come from; nothing on this page changes
          the backend's configuration.
        </p>
      </header>

      <div className="grid grid--settings">
        <Panel title="Application" source={ENDPOINTS.info}>
          {infoSection("application metadata", (sections) => sections.application)}
        </Panel>
        <Panel title="Safety" source={ENDPOINTS.info}>
          {infoSection("safety settings", (sections) => sections.safety)}
        </Panel>
        <Panel title="Market data configuration" source={ENDPOINTS.info}>
          {infoSection("market data configuration", (sections) => sections.marketData)}
        </Panel>
        <Panel title="Scheduler configuration" source={ENDPOINTS.info}>
          {infoSection("scheduler configuration", (sections) => sections.scheduler)}
        </Panel>
        <Panel title="Recorded scheduler activity" source={ENDPOINTS.readiness}>
          <ResourceView
            resource={readiness}
            what="recorded scheduler activity"
            onRetry={reloadReadiness}
          >
            {(data) => <RecordedActivity readiness={data} />}
          </ResourceView>
        </Panel>
        <Panel title="Research policy" source={ENDPOINTS.info}>
          {infoSection("research policy", (sections) => sections.researchPolicy)}
        </Panel>
        <Panel title="Integrations" source={ENDPOINTS.readiness}>
          <ResourceView resource={readiness} what="integration status" onRetry={reloadReadiness}>
            {(data) => <Integrations readiness={data} />}
          </ResourceView>
        </Panel>
      </div>
    </div>
  );
}
