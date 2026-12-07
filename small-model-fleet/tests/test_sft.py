"""Offline checks for the LoRA environment repair.

peft 0.21 refuses to attach any adapter while an unsupported torchao is
importable, and Kaggle ships torchao 0.10.0. The dry-run proved the failure;
these checks pin the version decision that prevents it. Nothing here installs,
uninstalls or imports torch or peft.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_sft as S  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


print("== version floor ==")
check("no torchao needs no action", S.needs_torchao_removal(None) is False)
check("empty string is treated as absent", S.needs_torchao_removal("") is False)
check("Kaggle's 0.10.0 is rejected", S.needs_torchao_removal("0.10.0") is True)
check("0.15.9 is rejected", S.needs_torchao_removal("0.15.9") is True)
check("the 0.16.0 floor is accepted", S.needs_torchao_removal("0.16.0") is False)
check("0.16 is treated as 0.16.0", S.needs_torchao_removal("0.16") is False)
check("a pre-release of the floor is rejected", S.needs_torchao_removal("0.16.0rc1") is True)
check("a newer release is accepted", S.needs_torchao_removal("0.18.2") is False)

print("== decision record ==")
fake = S.needs_torchao_removal("0.10.0")
check("the floor matches peft's own", S.TORCHAO_MINIMUM_VERSION == "0.16.0", S.TORCHAO_MINIMUM_VERSION)
check("a rejected version is a clean boolean", isinstance(fake, bool) and fake)

host = S.ensure_lora_environment(remove=False)
check("host check reports without touching the environment",
      host["action"] in ("none", "would_uninstall") and "torchao_installed" in host, host)
check("host check made no deletion", S.ensure_lora_environment(remove=False)["action"] == host["action"])

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
