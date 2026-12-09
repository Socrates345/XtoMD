from xmd.core.envfile import keys_set


def test_a_key_is_set_when_it_has_a_value_in_the_file_or_the_environment(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# keys\nexport XMD_A='sekret'\nXMD_B=\nXMD_C=\"\"\nXMD_D = x\n", encoding="utf-8")
    monkeypatch.setenv("XMD_E", "from-shell")
    monkeypatch.delenv("XMD_B", raising=False)
    found = keys_set(env, ("XMD_A", "XMD_B", "XMD_C", "XMD_D", "XMD_E", "XMD_F"))
    assert found == {"XMD_A": True, "XMD_B": False, "XMD_C": False, "XMD_D": True, "XMD_E": True, "XMD_F": False}
    assert "sekret" not in repr(found)


def test_a_missing_file_only_leaves_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("XMD_A", raising=False)
    assert keys_set(tmp_path / "missing", ("XMD_A",)) == {"XMD_A": False}
