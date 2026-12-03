import Std
set_option autoImplicit false
namespace Research

def Sound {S O : Type} (observe : S → O) (safe : S → Prop) (accept : O → Prop) : Prop :=
  ∀ s, accept (observe s) → safe s

theorem sound_iff_fiber_pure {S O : Type} (observe : S → O) (safe : S → Prop)
    (accept : O → Prop) :
    Sound observe safe accept ↔
      ∀ o, accept o → ∀ s, observe s = o → safe s := by
  constructor
  · intro h o ha s hs
    apply h s
    rw [hs]
    exact ha
  · intro h s ha
    exact h (observe s) ha s rfl

theorem sample_not_sufficient :
    (∀ b : Bool, b = true → b = true) ∧ ¬ (∀ b : Bool, b = true) := by
  constructor
  · intro b h
    exact h
  · intro h
    have hf : (false : Bool) = true := h false
    cases hf

#print axioms sound_iff_fiber_pure
#print axioms sample_not_sufficient
end Research
