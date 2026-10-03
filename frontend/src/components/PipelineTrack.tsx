import type { StageName, StageView } from "../api/types";
import { describeCounts } from "../format";
import { StatusBadge } from "./StatusBadge";

const STAGE_LABEL: Record<StageName, string> = {
  collection: "Collection",
  research: "Research",
  report: "Report",
  delivery: "Delivery",
};

/**
 * Collection -> Research -> Report -> Delivery, in the order the backend
 * returns them. Each stage shows the state the backend decided; the counts are
 * there so a mixed stage stays inspectable, not to recompute the state.
 */
export function PipelineTrack({ stages }: { stages: StageView[] }) {
  return (
    <ol className="pipeline" aria-label="Research pipeline">
      {stages.map((stage, index) => (
        <li key={stage.stage} className="pipeline__stage" data-stage={stage.stage}>
          <span className="pipeline__step" aria-hidden="true">
            {index + 1}
          </span>
          <div className="pipeline__text">
            <span className="pipeline__name">{STAGE_LABEL[stage.stage] ?? stage.stage}</span>
            <StatusBadge status={stage.state} />
            <span className="pipeline__note">{describeCounts(stage.counts)}</span>
          </div>
        </li>
      ))}
    </ol>
  );
}
