import type { ScheduledGroupView } from "../api/types";
import { formatUtc } from "../format";
import { PipelineTrack } from "./PipelineTrack";

/**
 * One scheduled-time grouping: the jobs the backend grouped because they share
 * an exact scheduled time. It is labelled as exactly that - a grouping by
 * scheduled time - because the backend persists no identity for a pipeline
 * execution and this key is not one.
 */
export function ScheduledGroup({ group }: { group: ScheduledGroupView }) {
  return (
    <div className="group">
      <p className="group__key">
        <span className="group__label">Scheduled-time grouping</span>{" "}
        <time dateTime={group.scheduled_for}>{formatUtc(group.scheduled_for)}</time>{" "}
        <code className="group__raw" title="Grouping key as the backend reports it">
          {group.scheduled_for_key}
        </code>
      </p>
      <PipelineTrack stages={group.stages} />
      <p className="group__reports">
        {group.report_ids.length === 0
          ? "No report was recorded by this grouping's report jobs."
          : `${group.report_ids.length} report${group.report_ids.length === 1 ? "" : "s"} recorded by this grouping's report jobs.`}
      </p>
    </div>
  );
}
