import ROSBag.Association

namespace ROSBag

structure Trace where
  source : List Packet
  replay : List Packet
  readings : List Reading
  deriving DecidableEq

def points (xs : List Packet) : List Packet := xs.filter (·.kind == .point)

theorem mem_points {xs : List Packet} {p : Packet} :
    p ∈ points xs ↔ p ∈ xs ∧ p.kind = .point := by simp [points]

/-- Independent conditions on the transport. Tied packets are unordered in
the replay condition. Their causal relationships are specified separately. -/
abbrev Trace.Transport (t : Trace) : Prop :=
  (t.source.map Packet.row).Nodup ∧
  t.source.Perm t.replay ∧
  (∀ p ∈ t.source, p.Canonical) ∧
  t.source.Pairwise (fun a b =>
    a.received < b.received ∨ (a.received = b.received ∧ a.row < b.row)) ∧
  t.replay.Pairwise (fun a b => a.received ≤ b.received) ∧
  points t.source ≠ []

def Trace.transport (t : Trace) : Bool := decide t.Transport

abbrev Trace.OutputOrder (t : Trace) : Prop :=
  t.readings.map Reading.point = (points t.replay).map Packet.row

/-- Every source point has the *same prior transform* in both histories.
Readings are joined by point id and must also be in consumer delivery order. -/
structure Valid (t : Trace) : Prop where
  transport : t.Transport
  order : t.OutputOrder
  association : ∀ p ∈ t.source, p.kind = .point →
    ∃ q, LastPose t.source p q ∧ LastPose t.replay p q ∧
      q.stamp ≤ p.stamp ∧ bindPoint p q ∈ t.readings

def agrees (t : Trace) (p : Packet) : Bool :=
  match latest t.source p with
  | none => false
  | some q =>
    decide (latest t.replay p = some q) && decide (q.stamp ≤ p.stamp) &&
    decide (bindPoint p q ∈ t.readings)

def check (t : Trace) : Bool :=
  t.transport && decide t.OutputOrder && (points t.source).all (agrees t)

theorem replay_ids {t : Trace} (h : t.Transport) :
    (t.replay.map Packet.row).Nodup :=
  (h.2.1.map Packet.row).nodup_iff.mp h.1

theorem sound {t : Trace} (h : check t = true) : Valid t := by
  simp only [check, Trace.transport, Bool.and_eq_true, decide_eq_true_eq, List.all_eq_true] at h
  obtain ⟨⟨tr, order⟩, all⟩ := h
  refine ⟨tr, order, ?_⟩
  intro p member point
  have step := all p (mem_points.mpr ⟨member, point⟩)
  unfold agrees at step
  split at step
  · contradiction
  · rename_i q src
    simp only [Bool.and_eq_true, decide_eq_true_eq] at step
    exact ⟨q, (latest_iff tr.1 member).mp src,
      (latest_iff (replay_ids tr) (tr.2.1.mem_iff.mp member)).mp step.1.1, step.1.2, step.2⟩

theorem complete {t : Trace} (h : Valid t) : check t = true := by
  simp only [check, Trace.transport, Bool.and_eq_true, decide_eq_true_eq, List.all_eq_true]
  refine ⟨⟨h.transport, h.order⟩, ?_⟩
  intro p hp
  obtain ⟨member, point⟩ := mem_points.mp hp
  obtain ⟨q, src, play, stamp, obs⟩ := h.association p member point
  have a := (latest_iff h.transport.1 member).mpr src
  have b := (latest_iff (replay_ids h.transport)
    (h.transport.2.1.mem_iff.mp member)).mpr play
  simp [agrees, a, b, stamp, obs]

theorem refute {t : Trace} (h : check t = false) : ¬Valid t := by
  intro yes
  rw [complete yes] at h
  contradiction

private theorem by_key {α : Type} {xs : List α} {f : α → Nat} {a b : α}
    (keys : (xs.map f).Nodup) (ha : a ∈ xs) (hb : b ∈ xs) (eq : f a = f b) : a = b := by
  induction xs with
  | nil => contradiction
  | cons x xs ih =>
    rw [List.map_cons, List.nodup_cons] at keys
    rcases List.mem_cons.mp ha with left | left <;> rcases List.mem_cons.mp hb with right | right
    · exact left.trans right.symm
    · subst a
      exact absurd (List.mem_map.mpr ⟨b, right, eq.symm⟩) keys.1
    · subst b
      exact absurd (List.mem_map.mpr ⟨a, left, eq⟩) keys.1
    · exact ih keys.2 left right

theorem Trace.same_packet {t : Trace} (h : t.Transport) {a b : Packet}
    (source : a ∈ t.source) (delivered : b ∈ t.replay) (row : a.row = b.row) : a = b :=
  by_key h.1 source (h.2.1.mem_iff.mpr delivered) row

namespace Valid
variable {t : Trace}

theorem unique_outputs (h : Valid t) : (t.readings.map Reading.point).Nodup := by
  rw [h.order]
  exact (List.filter_sublist.map Packet.row).nodup (replay_ids h.transport)

/-- Converse coverage. Each recorded result is explained by one concrete
source point and its unique pair of identical preceding TF packets. -/
theorem provenance (h : Valid t) {r : Reading} (seen : r ∈ t.readings) :
    ∃ p q, p ∈ t.source ∧ p.kind = .point ∧ LastPose t.source p q ∧
      LastPose t.replay p q ∧ q.stamp ≤ p.stamp ∧ r = bindPoint p q ∧
      (∀ p' ∈ t.source, p'.row = r.point → p' = p) ∧
      (∀ q', LastPose t.replay p q' → q' = q) := by
  have row : r.point ∈ t.readings.map Reading.point := List.mem_map.mpr ⟨r, seen, rfl⟩
  rw [h.order] at row
  obtain ⟨p, hit, rid⟩ := List.mem_map.mp row
  obtain ⟨mem, kind⟩ := mem_points.mp hit
  have source := h.transport.2.1.mem_iff.mpr mem
  obtain ⟨q, src, play, time, obs⟩ := h.association p source kind
  exact ⟨p, q, source, kind, src, play, time, by_key h.unique_outputs seen obs rid.symm,
    fun _ member same => by_key h.transport.1 member source (same.trans rid.symm),
    fun _ other => other.unique (replay_ids h.transport) play⟩

theorem replay_canonical (h : Valid t) {p : Packet} (mem : p ∈ t.replay) :
    p.Canonical :=
  h.transport.2.2.1 _ (h.transport.2.1.mem_iff.mpr mem)

end Valid
end ROSBag
