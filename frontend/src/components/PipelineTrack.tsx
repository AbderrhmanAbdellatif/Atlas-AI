import { StatusBadge } from "./StatusBadge";

export interface PipelineStage {
  name: string;
  /** Backend job type this stage corresponds to (app/database/models.py JobType). */
  jobType: string;
  /** Backend-reported status of the stage's latest attempt, or null when unknown. */
  status: string | null;
  note: string;
}

/**
 * Collection -> Research -> Report -> Delivery. The order is the order of the
 * per-fire pipeline; each stage shows only what the backend reports for it.
 */
export function PipelineTrack({ stages }: { stages: PipelineStage[] }) {
  return (
    <ol className="pipeline" aria-label="Research pipeline">
      {stages.map((stage, index) => (
        <li key={stage.jobType} className="pipeline__stage" data-tone-status={stage.status ?? "none"}>
          <span className="pipeline__step" aria-hidden="true">
            {index + 1}
          </span>
          <div className="pipeline__text">
            <span className="pipeline__name">{stage.name}</span>
            <code className="pipeline__type">{stage.jobType}</code>
            <StatusBadge status={stage.status} label={stage.status ?? "no data"} />
            <span className="pipeline__note">{stage.note}</span>
          </div>
        </li>
      ))}
    </ol>
  );
}
