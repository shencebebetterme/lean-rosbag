import Std

/-! A closed ROS 2 profile. The bytes compared with the two recordings include
the encapsulation and padding. We use little-endian 32-bit words throughout. -/
namespace ROSBag

structure Vec where
  x : Int
  y : Int
  z : Int
  deriving DecidableEq

inductive Kind where
  | point   -- geometry_msgs/msg/PointStamped
  | shift   -- map ← sensor, identity quaternion
  | half    -- map ← sensor, half turn about Z
  deriving DecidableEq

structure Packet where
  row : Nat
  received : Nat
  stamp : Nat
  sensor : List Nat
  kind : Kind
  xyz : Vec
  cdr : List Nat
  deriving DecidableEq

namespace CDR

/-- Binary64 magnitude of an exactly representable unsigned integer. -/
def magnitude (n : Nat) : Nat :=
  if n = 0 then 0 else
    let k := n.log2
    (1023 + k) * 2^52 + (n - 2^k) * 2^(52 - k)

def bits (v : Int) : Nat :=
  (if v < 0 then 2^63 else 0) + magnitude v.natAbs

/-- Interpret regular, nonnegative, integral binary64 values in this profile. -/
def unsigned (m : Nat) : Nat :=
  if m = 0 then 0 else
    let k := m / 2^52 - 1023
    2^k + (m % 2^52) / 2^(52 - k)

def decode (word : Nat) : Int :=
  if word < 2^63 then ↑(unsigned word) else -↑(unsigned (word - 2^63))

theorem magnitude_exact {n : Nat} (bound : n ≤ 2^20) :
    magnitude n < 2^63 ∧ unsigned (magnitude n) = n := by
  by_cases hz : n = 0
  · simp [hz, magnitude, unsigned]
  have e : n.log2 < 21 := (Nat.log2_lt hz).mpr (by omega)
  have lo := Nat.log2_self_le hz
  have hi := Nat.lt_log2_self (n := n)
  rw [Nat.pow_succ] at hi
  let frac := (n - 2^n.log2) * 2^(52 - n.log2)
  have small : frac < 2^52 := by
    have h := Nat.mul_lt_mul_of_pos_right
      (show n - 2^n.log2 < 2^n.log2 by omega)
      (show 2^(52 - n.log2) > 0 from Nat.pow_pos (by decide))
    rw [← Nat.pow_add, show n.log2 + (52 - n.log2) = 52 by omega] at h
    exact h
  have expand : magnitude n = (1023 + n.log2) * 2^52 + frac := by
    simp only [magnitude, ite_eq_right hz, frac]
  have fields :
      0 < magnitude n ∧ magnitude n < 2^63 ∧
      magnitude n / 2^52 = 1023 + n.log2 ∧ magnitude n % 2^52 = frac := by
    rw [expand]
    omega
  refine ⟨fields.2.1, ?_⟩
  unfold unsigned
  rw [ite_eq_right (Nat.ne_of_gt fields.1), fields.2.2.1, fields.2.2.2]
  dsimp only [frac]
  rw [Nat.add_sub_cancel_left, Nat.mul_div_cancel _ (Nat.pow_pos (by decide))]
  omega

/-- No coordinate rounding and no sign-bit collision over the supported range. -/
theorem bits_exact {v : Int} (bound : v.natAbs ≤ 2^20) :
    bits v < 2^64 ∧ decode (bits v) = v := by
  obtain ⟨small, recover⟩ := magnitude_exact bound
  unfold decode bits
  split <;> split <;> first | omega | simp only [Nat.add_sub_cancel_left, Nat.zero_add, recover] <;> omega

def double (v : Int) : List Nat := [bits v % 2^32, bits v / 2^32]

/-- Four bytes to a word. Zero-fill the final partial word for alignment. -/
def words : List Nat → List Nat
  | [] => []
  | [a] => [a]
  | [a, b] => [a + 256*b]
  | [a, b, c] => [a + 256*b + 65536*c]
  | a :: b :: c :: d :: xs => (a + 256*b + 65536*c + 16777216*d) :: words xs

def name (sensor : List Nat) : List Nat :=
  (sensor.length + 1) :: words (sensor ++ [0])

def mapFrame : List Nat := [109, 97, 112]

def alignDouble (body : List Nat) : List Nat :=
  if body.length % 2 = 0 then body else body ++ [0]

def encode (p : Packet) : List Nat :=
  let stamp := [p.stamp / 1000000000, p.stamp % 1000000000]
  let header := match p.kind with
    | .point => stamp ++ name p.sensor
    | _ => [1] ++ stamp ++ name mapFrame ++ name p.sensor
  let rotation := match p.kind with
    | .point => []
    | .shift => double 0 ++ double 0 ++ double 0 ++ double 1
    | .half => double 0 ++ double 0 ++ double 1 ++ double 0
  [256] ++ alignDouble header ++ double p.xyz.x ++ double p.xyz.y ++ double p.xyz.z ++ rotation

end CDR

abbrev Packet.Canonical (p : Packet) : Prop :=
  0 < p.row ∧ p.row < 2^32 ∧ p.received < 2^63 ∧ p.stamp < 2^31 * 1000000000 ∧
  p.xyz.x.natAbs ≤ 2^20 ∧ p.xyz.y.natAbs ≤ 2^20 ∧ p.xyz.z.natAbs ≤ 2^20 ∧
  p.sensor ≠ [] ∧ p.sensor.length ≤ 32 ∧ p.sensor ≠ CDR.mapFrame ∧
  (∀ b ∈ p.sensor, 0 < b ∧ b < 128) ∧ p.cdr = CDR.encode p

end ROSBag
