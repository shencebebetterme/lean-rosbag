import ROSBag.Policy

namespace ROSBag

/-- A disagreement in transform identity. Projected world coordinates may coincide. -/
structure Conflict where
  point : Nat
  expected : Nat
  applied : Nat
  sourceXYZ : Vec
  replayXYZ : Vec
  deriving DecidableEq

def Trace.conflicts (t : Trace) : List Conflict :=
  (points t.source).filterMap fun p => do
    let a ← latest t.source p
    let b ← latest t.replay p
    if a.row = b.row then none else
      some ⟨p.row, a.row, b.row, (bindPoint p a).xyz, (bindPoint p b).xyz⟩

def predict (xs : List Packet) (p : Packet) : Option Reading :=
  (latest xs p).map (bindPoint p)

def Reading.position (r : Reading) := (r.point, r.xyz)

def fresh (xs : List Packet) : Bool :=
  (points xs).all fun p =>
    match latest xs p with
    | none => false
    | some q => decide (q.stamp ≤ p.stamp)

def Trace.timely (t : Trace) := fresh t.source && fresh t.replay

def Trace.consumerMatches (t : Trace) : Bool :=
  decide ((points t.replay).map (predict t.replay) = t.readings.map some)

def Trace.valuesMatch (t : Trace) : Bool :=
  decide (((points t.source).map (fun p => (predict t.source p).map Reading.position)).Perm
    (t.readings.map (fun r => some r.position)))

namespace Valid
variable {t : Trace}

theorem shared (h : Valid t) {p : Packet} (hp : p ∈ points t.source) :
    ∃ q, latest t.source p = some q ∧ latest t.replay p = some q := by
  obtain ⟨src, kind⟩ := mem_points.mp hp
  obtain ⟨q, a, b, _⟩ := h.association p src kind
  exact ⟨q, (latest_iff h.transport.1 src).mpr a, (latest_iff (replay_ids h.transport)
    (h.transport.2.1.mem_iff.mp src)).mpr b⟩

theorem no_conflicts (h : Valid t) : t.conflicts = [] := by
  apply List.filterMap_eq_nil_iff.mpr
  intro p hp
  obtain ⟨_, a, b⟩ := h.shared hp
  simp [a, b]

private theorem matched (xs : List Packet) (ps : List Packet) (rs : List Reading)
    (ids : ps.map Packet.row = rs.map Reading.point)
    (holds : ∀ p ∈ ps, ∀ r ∈ rs, p.row = r.point → predict xs p = some r) :
    ps.map (predict xs) = rs.map some := by
  induction ps generalizing rs with
  | nil => simp_all
  | cons p ps ih =>
    cases rs with
    | nil => simp at ids
    | cons r rs =>
      simp only [List.map_cons, List.cons.injEq] at ids ⊢
      exact ⟨holds _ (by simp) _ (by simp) ids.1,
        ih rs ids.2 (fun a ha b hb => holds a (by simp [ha]) b (by simp [hb]))⟩

/-- Replaying the consumer computation is forced by the existential spec. -/
theorem prediction (h : Valid t) :
    (points t.replay).map (predict t.replay) = t.readings.map some := by
  apply matched _ _ _ h.order.symm
  intro p hp r hr eq
  obtain ⟨_, _, _, _, _, play, _, bind, sole, _⟩ := h.provenance hr
  obtain ⟨mem, _⟩ := mem_points.mp hp
  have same := sole _ (h.transport.2.1.mem_iff.mpr mem) eq
  subst p
  simp [predict, (latest_iff (replay_ids h.transport) mem).mpr play, bind]

/-- Across arbitrary legal interleavings, complete source predictions and
consumer outputs form the same multiset, including the parent ids. -/
theorem conservation (h : Valid t) :
    ((points t.source).map (predict t.source)).Perm (t.readings.map some) := by
  have same : (points t.source).map (predict t.source) =
      (points t.source).map (predict t.replay) := by
    apply List.map_eq_map_iff.mpr
    intro p hp
    obtain ⟨_, a, b⟩ := h.shared hp
    simp [predict, a, b]
  rw [same, ← h.prediction]
  exact (h.transport.2.1.filter _).map _

theorem values_match (h : Valid t) : t.valuesMatch = true := by
  unfold Trace.valuesMatch
  apply decide_eq_true
  simpa [Function.comp_def] using h.conservation.map (Option.map Reading.position)

/-- An adjacent equal-time swap on independent sensors is always allowed
if the consumer emits the same readings in their new delivery order. -/
theorem swap_independent (h : Valid t) {pre post : List Packet} {a b : Packet}
    (part : t.replay = pre ++ a :: b :: post) (tie : a.received = b.received)
    (other : a.sensor ≠ b.sensor) {rs : List Reading} (same : t.readings.Perm rs)
    (order : rs.map Reading.point = (points (pre ++ b :: a :: post)).map Packet.row) :
    Valid ⟨t.source, pre ++ b :: a :: post, rs⟩ := by
  have perm : t.replay.Perm (pre ++ b :: a :: post) := by
    rw [part]
    exact (List.Perm.swap b a post).append_left pre
  obtain ⟨ids, packets, canonical, sorted, times, nonempty⟩ := h.transport
  have monotone : (pre ++ b :: a :: post).Pairwise
      (fun x y => x.received ≤ y.received) := by
    rw [part] at times
    simp only [List.pairwise_append, List.pairwise_cons, List.forall_mem_cons, tie] at times ⊢
    exact ⟨times.1, times.2.1, fun x hx => by
      obtain ⟨first, second, rest⟩ := times.2.2 x hx
      exact ⟨second, first, rest⟩⟩
  have tr : Trace.Transport ⟨t.source, pre ++ b :: a :: post, rs⟩ :=
    ⟨ids, packets.trans perm, canonical, sorted, monotone, nonempty⟩
  refine ⟨tr, order, ?_⟩
  intro p mem kind
  obtain ⟨q, src, play, stamp, read⟩ := h.association p mem kind
  have replay := packets.mem_iff.mp mem
  have old := (latest_iff (replay_ids h.transport) replay).mpr play
  rw [part, latest_independent pre post p a b other] at old
  exact ⟨q, src, (latest_iff (replay_ids tr) (perm.mem_iff.mp replay)).mp old,
    stamp, same.mem_iff.mp read⟩

end Valid

theorem LastPose.mem {xs : List Packet} {p q : Packet} (h : LastPose xs p q) : q ∈ xs := by
  obtain ⟨_, _, _, part, _⟩ := h.2.2
  simp [part]

theorem fresh_iff {xs : List Packet} : fresh xs = true ↔
    ∀ p ∈ points xs, ∃ q, latest xs p = some q ∧ q.stamp ≤ p.stamp := by
  unfold fresh
  rw [List.all_eq_true]
  constructor
  · intro ready p mem
    have ok := ready p mem
    cases eq : latest xs p with
    | none => simp [eq] at ok
    | some q => exact ⟨q, rfl, by simpa [eq] using ok⟩
  · intro ready p mem
    obtain ⟨_, found, ok⟩ := ready p mem
    simp [found, ok]

/-- The reported diagnostics give another complete decision procedure.
The values-only comparison is deliberately absent. -/
theorem diagnostic_iff {t : Trace} : Valid t ↔
    t.transport = true ∧ t.timely = true ∧ t.consumerMatches = true ∧ t.conflicts = [] := by
  simp only [Trace.transport, Trace.timely, Trace.consumerMatches, Bool.and_eq_true,
    decide_eq_true_eq, fresh_iff]
  constructor
  · intro h
    refine ⟨h.transport, ⟨?_, ?_⟩, h.prediction, h.no_conflicts⟩
    · intro p hp
      obtain ⟨src, kind⟩ := mem_points.mp hp
      obtain ⟨q, found, _, stamp, _⟩ := h.association p src kind
      exact ⟨q, (latest_iff h.transport.1 src).mpr found, stamp⟩
    · intro p hp
      obtain ⟨seen, kind⟩ := mem_points.mp hp
      obtain ⟨q, _, found, stamp, _⟩ := h.association p (h.transport.2.1.mem_iff.mpr seen) kind
      exact ⟨q, (latest_iff (replay_ids h.transport) seen).mpr found, stamp⟩
  · rintro ⟨tr, ⟨source, replay⟩, outputs, clean⟩
    refine ⟨tr, ?_, ?_⟩
    · have keys := congrArg (List.map (fun r => (r.map Reading.point).getD 0)) outputs
      simp [Function.comp_def] at keys
      unfold Trace.OutputOrder
      rw [← keys]
      apply List.map_inj_left.mpr
      intro p mem
      obtain ⟨_, found, _⟩ := replay p mem
      simp [predict, found, bindPoint]
    · intro p member kind
      have play := tr.2.1.mem_iff.mp member
      have src := mem_points.mpr ⟨member, kind⟩
      have dst := mem_points.mpr ⟨play, kind⟩
      obtain ⟨a, left, time⟩ := source p src
      obtain ⟨b, right, _⟩ := replay p dst
      have aa := (latest_iff tr.1 member).mp left
      have bb := (latest_iff (replay_ids tr) play).mp right
      have consistent := List.filterMap_eq_nil_iff.mp clean p src
      have id : a.row = b.row := by
        by_cases eq : a.row = b.row
        · exact eq
        · simp [left, right, eq] at consistent
      have eq := Trace.same_packet tr aa.mem bb.mem id
      subst b
      refine ⟨a, aa, bb, time, ?_⟩
      have seen : predict t.replay p ∈ (points t.replay).map (predict t.replay) :=
        List.mem_map.mpr ⟨p, dst, rfl⟩
      rw [outputs, List.mem_map] at seen
      obtain ⟨r, ok, pr⟩ := seen
      simp only [predict, right, Option.map_some, Option.some.injEq] at pr
      exact pr ▸ ok

end ROSBag
