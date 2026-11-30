import Mathlib.Tactic

/-!
# SokoPulse formal verification

Machine-checked proofs of the financial arithmetic used by `soko_pulse/calc.py`.
Everything is stated over `Rat` (exact rationals, no floating point).
If this file compiles, these properties hold by mathematical necessity.
-/

namespace SokoPulse

/-- Estimated round-trip broker cost rate: 1.6% of trade value. -/
def feeRate : Rat := 16 / 1000

/-- Broker fee is proportional to trade value (matches calc.broker_fee). -/
def brokerFee (value : Rat) : Rat := value * feeRate

/-- Allocation amount for a percentage split of total capital. -/
def allocAmount (total pct : Rat) : Rat := total * pct / 100

/-- Break-even sell price: the price at which round-trip fees are recovered
    (matches calc.share_math.breakeven_sell_price). -/
def breakeven (price : Rat) : Rat := price * (1 + feeRate)

/-- Compound growth of `capital` at monthly rate `r` for `n` months
    (discrete monthly accrual, the basis of calc.required_capital). -/
def growth (capital r : Rat) : Nat → Rat
  | 0 => capital
  | n + 1 => growth capital r n * (1 + r)

/-- Capital required to gain `g` at monthly rate `r` over `n` months:
    the exact inverse of `growth`. -/
noncomputable def requiredCapital (g r : Rat) (n : Nat) : Rat :=
  g / ((1 + r) ^ n - 1)

/-! ## Theorems -/

/-- A two-way allocation is exhaustive: the parts sum to the whole. -/
theorem alloc_sum_two (total a b : Rat) (h : a + b = 100) :
    allocAmount total a + allocAmount total b = total := by
  unfold allocAmount
  field_simp
  rw [h]

/-- A four-way allocation (e.g. 40/25/20/15) is exhaustive. -/
theorem alloc_sum_four (total a b c d : Rat) (h : a + b + c + d = 100) :
    allocAmount total a + allocAmount total b + allocAmount total c
      + allocAmount total d = total := by
  unfold allocAmount
  field_simp
  rw [h]

/-- Fees scale linearly: fee on k×value is k×fee on value.
    Consequence: no fee surprises at larger position sizes. -/
theorem fee_proportional (k v : Rat) :
    brokerFee (k * v) = k * brokerFee v := by
  unfold brokerFee
  ring

/-- The break-even formula: selling at breakeven recovers cost plus fees
    exactly (shares × breakeven = cost + fees). -/
theorem breakeven_exact (price shares : Rat) (hsh : shares ≠ 0) :
    shares * breakeven price = shares * price + shares * price * feeRate := by
  unfold breakeven
  ring

/-- Corollary: breakeven price equals price × (1 + feeRate) — exactly the
    formula implemented in calc.share_math. -/
theorem breakeven_formula (price : Rat) :
    breakeven price = price + price * feeRate := by
  unfold breakeven
  ring

/-- Compound growth over n months equals capital times (1+r)ⁿ —
    connecting the recursive definition to the closed form. -/
theorem growth_pow (x r : Rat) : ∀ n : Nat, growth x r n = x * (1 + r) ^ n := by
  intro n
  induction n with
  | zero => simp [growth]
  | succ m ih =>
      rw [growth, ih, pow_succ]
      ring

/-- Sanity: one month at rate r grows capital by exactly r×capital. -/
theorem growth_one_month (capital r : Rat) :
    growth capital r 1 = capital + capital * r := by
  simp [growth]
  ring

/-- The core guarantee of calc.required_capital: after n months, the required
    capital has grown by exactly the target gain g. Positivity of the
    denominator holds whenever r > 0 and n ≥ 1. -/
theorem required_capital_inverse (g r : Rat) (n : Nat)
    (h : (1 + r) ^ n - 1 ≠ 0) :
    growth (requiredCapital g r n) r n = requiredCapital g r n + g := by
  rw [growth_pow, requiredCapital]
  field_simp
  ring

end SokoPulse

/-! Numeric cross-check vectors — these must equal Python's outputs. -/

#eval SokoPulse.breakeven (2750 : Rat)                -- CRDB break-even at close
#eval SokoPulse.brokerFee (800_000 : Rat)             -- fee on an 800k CRDB order
#eval (2_000_000 : Rat) * (13/12/100)                 -- 1-month gain on 2M at 13%/yr
#eval (50_000 : Rat) / (13/12/100)                    -- capital needed for a 50k 1-month gain
