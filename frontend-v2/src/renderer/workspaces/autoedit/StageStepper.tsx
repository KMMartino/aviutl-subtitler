import { useI18n } from "../../i18n";
import { STAGE_ORDER, type StageStatus } from "../../state/runReducer";
import { Stepper } from "../../ui/Stepper";

// Names emitted by the canonical Auto-Edit runner.
const autoEditOrder = [
  "source_evidence",
  "integrated_collection",
  "source_thoughts",
  "shared_structure",
  "macro_culling",
  "local_planning",
  "requested_context",
  "performance_context",
  "semantic_handoffs",
  "narration_consolidation",
  "global_integrity",
  "export",
];

export function StageStepper({
  stages,
}: {
  stages: Readonly<Record<string, StageStatus>>;
}) {
  const { statusLabel } = useI18n();
  const names = Object.keys(stages);
  const hasCanonicalStages = autoEditOrder.some((name) => name in stages);
  const hasLegacyProgress = STAGE_ORDER.some(
    (name) => stages[name] && stages[name] !== "pending",
  );
  const legacy = !hasCanonicalStages && hasLegacyProgress;
  const order = legacy ? [...STAGE_ORDER] : autoEditOrder;
  const additional = names.filter(
    (name) =>
      !order.includes(name) &&
      (!STAGE_ORDER.some((legacyName) => name === legacyName) ||
        stages[name] !== "pending"),
  );
  return (
    <Stepper
      steps={[...order, ...additional].map((id) => ({
        id,
        label: statusLabel(id),
        status: stages[id] ?? "pending",
      }))}
    />
  );
}
