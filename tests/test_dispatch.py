"""Both dispatch register layouts, without redistributing any Resolve bytes."""
import pytest

from aacpatch.additive import build_patch_args, resolve_addresses
from aacpatch.sites import SIGNATURES
from test_signature import FakeElfMap


@pytest.mark.parametrize("register,opcode", [(15, "ff"), (12, "fc")])
def test_dispatch_register_is_decoded_from_unique_site(register, opcode):
    # Synthetic instructions implementing the documented compares. The branch
    # reaches an arbitrary nearby test address, not a protected binary fragment.
    gate = bytes.fromhex(f"41 81 {opcode} 33 70 6d 2e 0f 84 00 00 00 00")
    if register == 12:
        gate += bytes.fromhex("41 81 fc 45 4e 4f 4e 0f 84 00 00 00 00")
    # Build the other anchors from their public, synthetic signature definitions.
    data = bytearray(gate + b"\x90" * 32)
    for name in ("gate2_count", "gate3a_fetch", "gate3b_attach", "gate3c_sizegate"):
        sig = next(s for s in SIGNATURES if s.name == name)
        data.extend(sig._pm[0])
        data.extend(b"\x90" * 32)
    buf = bytes(data)
    addresses = resolve_addresses(buf, FakeElfMap(len(buf)))
    assert addresses["g1_register"] == register
    clauses = build_patch_args(addresses)
    assert any(f"redirect(r{register},0x61616320," in arg for arg in clauses)
