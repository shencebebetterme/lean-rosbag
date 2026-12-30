import ROSBag.Audit

/-! A conservative repair for the bridge convention sequence = source row.
This proof is about packet order. The output is read again independently. -/
namespace ROSBag

def beforeOrEqual (a b : Packet) : Bool :=
  decide (a.received < b.received ∨ (a.received = b.received ∧ a.row ≤ b.row))

def restore (xs : List Packet) := xs.mergeSort beforeOrEqual

theorem restore_source {t : Trace} (h : t.Transport) : restore t.replay = t.source := by
  have trans : ∀ a b c, beforeOrEqual a b = true → beforeOrEqual b c = true →
      beforeOrEqual a c = true := by
    intro a b c
    simp only [beforeOrEqual, decide_eq_true_eq]
    omega
  have total : ∀ a b, (beforeOrEqual a b || beforeOrEqual b a) = true := by
    intro a b
    simp only [beforeOrEqual, Bool.or_eq_true, decide_eq_true_eq]
    omega
  have perm := (List.mergeSort_perm t.replay beforeOrEqual).trans h.2.1.symm
  have ids := (perm.map Packet.row).nodup_iff.mpr h.1
  rw [List.nodup_iff_pairwise_ne, List.pairwise_map] at ids
  have ordered := (List.pairwise_mergeSort trans total t.replay).and ids
  apply List.Perm.eq_of_pairwise _ _ h.2.2.2.1 perm
  · intro a b _ _ ab ba
    omega
  · apply ordered.imp
    intro a b
    simp only [beforeOrEqual, decide_eq_true_eq]
    omega

def Trace.restored (t : Trace) (rs : List Reading) : Trace :=
  ⟨t.source, restore t.replay, rs⟩

/-- Completely regenerate the consumer stream after sorting. The previous
consumer readings may have arbitrary errors. Freshness of the *source* is
required, because ordering alone cannot supply an absent transform. -/
theorem restore_valid {t : Trace} {rs : List Reading} (h : t.Transport)
    (ready : fresh t.source = true)
    (replayed : (t.restored rs).consumerMatches = true) : Valid (t.restored rs) := by
  unfold Trace.restored at replayed ⊢
  rw [restore_source h] at replayed ⊢
  obtain ⟨ids, _, bytes, sorted, _, hasPoints⟩ := h
  apply diagnostic_iff.mpr
  refine ⟨decide_eq_true ?_, ?_, replayed, ?_⟩
  · exact ⟨ids, List.Perm.refl _, bytes, sorted, sorted.imp (by intro x y; omega), hasPoints⟩
  · simp [Trace.timely, ready]
  · apply List.filterMap_eq_nil_iff.mpr
    intro p mem
    obtain ⟨_, found, _⟩ := fresh_iff.mp ready p mem
    simp [found]

end ROSBag
