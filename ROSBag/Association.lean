import ROSBag.Wire

namespace ROSBag

/-- World coordinates for an identity or half-turn pose. Only transforms are
applied by the policy. -/
def world (half : Bool) (offset localPoint : Vec) : Vec :=
  if half then
    ⟨offset.x - localPoint.x, offset.y - localPoint.y, offset.z + localPoint.z⟩
  else
    ⟨offset.x + localPoint.x, offset.y + localPoint.y, offset.z + localPoint.z⟩

/-- Exact blind spot of the identity-to-half-turn probe. -/
theorem world_collision (a b p : Vec) :
    world false a p = world true b p ↔
      2 * p.x = b.x - a.x ∧ 2 * p.y = b.y - a.y ∧ a.z = b.z := by
  simp [world]
  omega

theorem distinguishing_probe {a b p q : Vec}
    (fixed : world false a p = world true b p)
    (change : q.x ≠ p.x ∨ q.y ≠ p.y) : world false a q ≠ world true b q := by
  rw [world_collision] at fixed
  intro other
  rw [world_collision] at other
  omega

structure Reading where
  point : Nat
  calibration : Nat
  xyz : Vec
  deriving DecidableEq

def bindPoint (p q : Packet) : Reading :=
  ⟨p.row, q.row, world (q.kind == .half) q.xyz p.xyz⟩

/-- This specification uses literal prefix, interval and suffix witnesses.
A transform for another sensor does not shadow q. -/
def LastPose (xs : List Packet) (p q : Packet) : Prop :=
  q.sensor = p.sensor ∧ q.kind ≠ .point ∧
    ∃ before between after,
      xs = (before ++ q :: between) ++ p :: after ∧
      ∀ r ∈ between, r.sensor = p.sensor → r.kind = .point

def poseFor (p q : Packet) := q.sensor == p.sensor && q.kind != .point

/-- Executable lookup. Search backwards only up to the requested packet. -/
def latest (xs : List Packet) (p : Packet) : Option Packet :=
  ((xs.takeWhile (· != p)).reverse.find? (poseFor p))

theorem cut {xs : List Packet} {p : Packet} {before after : List Packet}
    (ids : (xs.map Packet.row).Nodup) (part : xs = before ++ p :: after) :
    xs.takeWhile (· != p) = before := by
  subst xs
  rw [List.map_append, List.nodup_append] at ids
  have avoid : ∀ q ∈ before, (q != p) = true := by
    intro q h
    simp only [bne_iff_ne]
    rintro rfl
    exact ids.2.2 _ (List.mem_map.mpr ⟨q, h, rfl⟩) _ (by simp) rfl
  rw [List.takeWhile_append_of_pos avoid]
  simp

theorem latest_iff {xs : List Packet} {p q : Packet}
    (ids : (xs.map Packet.row).Nodup) (present : p ∈ xs) :
    latest xs p = some q ↔ LastPose xs p q := by
  unfold latest
  rw [List.find?_eq_some_iff_append]
  constructor
  · rintro ⟨matchQ, between, before, eq, clean⟩
    obtain ⟨pre, post, part⟩ := List.mem_iff_append.mp present
    rw [cut ids part] at eq
    have back := congrArg List.reverse eq
    simp only [List.reverse_reverse, List.reverse_append, List.reverse_cons,
               List.append_assoc, List.singleton_append] at back
    rw [back] at part
    simp [poseFor] at matchQ
    refine ⟨matchQ.1, matchQ.2, before.reverse, between.reverse, post, part, ?_⟩
    intro r mem same
    have h := clean r (List.mem_reverse.mp mem)
    simpa [poseFor, same] using h
  · rintro ⟨same, kind, before, between, after, part, clean⟩
    refine ⟨by simp [poseFor, same, kind], between.reverse, before.reverse, ?_, ?_⟩
    · rw [cut ids part]
      simp [List.reverse_append]
    · intro r mem
      have h := clean r (List.mem_reverse.mp mem)
      by_cases same : r.sensor = p.sensor
      · simp [poseFor, same, h same]
      · simp [poseFor, same]

theorem LastPose.unique {xs : List Packet} {p q r : Packet}
    (ids : (xs.map Packet.row).Nodup) (h : LastPose xs p q) (k : LastPose xs p r) :
    q = r := by
  have present : p ∈ xs := by
    obtain ⟨_, _, _, part, _⟩ := h.2.2
    simp [part]
  have a := (latest_iff ids present).mpr h
  rw [(latest_iff ids present).mpr k] at a
  exact (Option.some.inj a).symm

/-- Even when the queried point is itself swapped, a packet on another
sensor cannot alter this lookup. The timestamp guard is separate. -/
theorem latest_independent (pre post : List Packet) (p a b : Packet)
    (ind : a.sensor ≠ b.sensor) :
    latest (pre ++ a :: b :: post) p = latest (pre ++ b :: a :: post) p := by
  have ne : a ≠ b := fun h => ind (congrArg Packet.sensor h)
  by_cases ha : a = p
  · subst p
    simp [latest, List.takeWhile_append, Ne.symm ne]
    split <;> simp [poseFor, Ne.symm ind]
  by_cases hb : b = p
  · subst p
    simp [latest, List.takeWhile_append, ne]
    split <;> simp [poseFor, ind]
  simp [latest, List.takeWhile_append, ha, hb]
  split
  · by_cases same : a.sensor = p.sensor
    · have diff : b.sensor ≠ p.sensor := same ▸ Ne.symm ind
      simp [List.find?_append, List.find?_cons, poseFor, diff]
    · simp [List.find?_append, List.find?_cons, poseFor, same]
  · rfl

end ROSBag
