"""定义层补种：卷里缺的默认值要补上，卷里有的不能动。

线上就是这套逻辑缺位，导致仓库里新加的 comics-studio 项目与八个专家在已有部署上
永远不出现——命名卷只在第一次创建时拷一次镜像内容。
"""

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_seed", REPO_ROOT / "web" / "seed.py")
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)

TARGETS = (("06-experts", "mounts/06-experts"),)


def _defaults(tmp_path, files):
    root = tmp_path / "defaults"
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _targets(tmp_path):
    return ((folder, str(tmp_path / mount)) for folder, mount in TARGETS)


def _apply(tmp_path, **kwargs):
    return seed.apply(
        defaults=kwargs.pop("defaults", _defaults(tmp_path, {})),
        targets=_targets(tmp_path),
        state_path=tmp_path / "state" / "seeded.json",
        **kwargs,
    )


def test_seeds_missing_files_and_keeps_user_edits(tmp_path):
    """缺的补进来；同名文件已存在就一字不动——那是用户在卷里改过的版本。"""
    existing = tmp_path / "mounts" / "06-experts" / "reviewer" / "expert.md"
    existing.parent.mkdir(parents=True)
    existing.write_text("用户改过的内容", encoding="utf-8")

    defaults = _defaults(tmp_path, {
        "06-experts/reviewer/expert.md": "镜像里的旧内容",
        "06-experts/topic-strategist/expert.md": "新的专家卡",
        "06-experts/topic-strategist/persona.md": "新的人设",
    })
    added = _apply(tmp_path, defaults=defaults)

    assert sorted(added) == [
        "06-experts/topic-strategist/expert.md",
        "06-experts/topic-strategist/persona.md",
    ]
    assert existing.read_text(encoding="utf-8") == "用户改过的内容"
    assert (tmp_path / "mounts/06-experts/topic-strategist/persona.md").exists()


def test_second_run_is_a_no_op(tmp_path):
    """补过就不再补：每次重启都往卷里写一遍，等于把用户的删除动作当没发生。"""
    defaults = _defaults(tmp_path, {"06-experts/a/expert.md": "x"})
    assert len(_apply(tmp_path, defaults=defaults)) == 1
    assert _apply(tmp_path, defaults=defaults) == []


def test_user_deleted_seeded_file_is_not_resurrected(tmp_path):
    """补进去的东西用户删了就是删了，重启不能复活。"""
    defaults = _defaults(tmp_path, {"06-experts/a/expert.md": "x"})
    _apply(tmp_path, defaults=defaults)
    (tmp_path / "mounts/06-experts/a/expert.md").unlink()

    assert _apply(tmp_path, defaults=defaults) == []
    assert not (tmp_path / "mounts/06-experts/a/expert.md").exists()


def test_preexisting_file_deleted_by_user_stays_deleted(tmp_path):
    """卷里原本就有的文件被删掉，也不能被镜像里的同名默认值顶回来。"""
    pre = tmp_path / "mounts" / "06-experts" / "b" / "expert.md"
    pre.parent.mkdir(parents=True)
    pre.write_text("老文件", encoding="utf-8")
    defaults = _defaults(tmp_path, {"06-experts/b/expert.md": "镜像默认"})

    assert _apply(tmp_path, defaults=defaults) == []  # 第一次只登记，不写
    pre.unlink()
    assert _apply(tmp_path, defaults=defaults) == []
    assert not pre.exists()


def test_missing_defaults_dir_is_harmless(tmp_path):
    """本机直跑、或镜像里没带副本时什么都不做。"""
    assert _apply(tmp_path, defaults=tmp_path / "不存在") == []


def test_can_be_switched_off(tmp_path, monkeypatch):
    defaults = _defaults(tmp_path, {"06-experts/a/expert.md": "x"})
    monkeypatch.setenv("AIEMPLOYEE_SEED", "off")
    assert _apply(tmp_path, defaults=defaults) == []


def test_follows_default_when_nobody_touched_the_file(tmp_path):
    """补进去之后没人动过，镜像里的默认值改了就应该跟——否则改仓库等于没改。"""
    mount = tmp_path / "mounts" / "06-experts" / "a" / "expert.md"
    old = _defaults(tmp_path, {"06-experts/a/expert.md": "第一版"})
    _apply(tmp_path, defaults=old)
    assert mount.read_text(encoding="utf-8") == "第一版"

    new = _defaults(tmp_path, {"06-experts/a/expert.md": "第二版"})
    report = {}
    added = _apply(tmp_path, defaults=new, report=report)
    assert added == []  # 不是"补"，是"跟"
    assert report["followed"] == ["06-experts/a/expert.md"]
    assert mount.read_text(encoding="utf-8") == "第二版"


def test_stops_following_after_a_human_edit(tmp_path):
    """人改过之后，默认值再怎么变也不许盖回去。"""
    mount = tmp_path / "mounts" / "06-experts" / "a" / "expert.md"
    first = _defaults(tmp_path, {"06-experts/a/expert.md": "第一版"})
    _apply(tmp_path, defaults=first)
    mount.write_text("人手改的", encoding="utf-8")

    report = {}
    _apply(tmp_path, defaults=_defaults(tmp_path, {"06-experts/a/expert.md": "第二版"}), report=report)
    assert report["drifted"] == ["06-experts/a/expert.md"]
    assert mount.read_text(encoding="utf-8") == "人手改的"

    # 之后彻底归用户：再变也不报、不改
    report2 = {}
    _apply(tmp_path, defaults=_defaults(tmp_path, {"06-experts/a/expert.md": "第三版"}), report=report2)
    assert report2["drifted"] == []
    assert mount.read_text(encoding="utf-8") == "人手改的"


def test_preexisting_file_is_reported_once_and_never_overwritten(tmp_path):
    """老部署没有指纹：卷里已有且与镜像不同，第一次报一声，此后归用户。"""
    mount = tmp_path / "mounts" / "06-experts" / "b" / "expert.md"
    mount.parent.mkdir(parents=True)
    mount.write_text("老镜像或人改的", encoding="utf-8")

    report = {}
    _apply(tmp_path, defaults=_defaults(tmp_path, {"06-experts/b/expert.md": "仓库新版"}), report=report)
    assert report["drifted"] == ["06-experts/b/expert.md"]
    assert mount.read_text(encoding="utf-8") == "老镜像或人改的"

    report2 = {}
    _apply(tmp_path, defaults=_defaults(tmp_path, {"06-experts/b/expert.md": "仓库更新版"}), report=report2)
    assert report2["drifted"] == []
    assert mount.read_text(encoding="utf-8") == "老镜像或人改的"



def test_index_file_only_gets_missing_entries(tmp_path, monkeypatch):
    """registry 是派生索引：镜像里新增的条目要补进来，卷里已有的（含人加的）一条不动。"""
    # 测试只挂了 06-experts 一个目标，把索引规则指到它的相对路径上
    monkeypatch.setattr(seed, "DERIVED", ("06-experts/registry.yaml",))
    mount = tmp_path / "mounts" / "06-experts" / "registry.yaml"
    mount.parent.mkdir(parents=True)
    mount.write_text(
        "version: 1\nassets:\n- id: redteam\n  kind: expert\n  path: 06-experts/redteam\n"
        "- id: hand-made\n  kind: skill\n  path: 07-assets/skills/hand-made\n",
        encoding="utf-8",
    )
    defaults = _defaults(tmp_path, {
        "06-experts/registry.yaml": (
            "version: 1\nassets:\n"
            "- id: redteam\n  name: 改过名字也不该覆盖\n  path: 06-experts/redteam\n"
            "- id: topic-strategist\n  kind: expert\n  path: 06-experts/topic-strategist\n"
            "- id: release-steward\n  kind: expert\n  path: 06-experts/release-steward\n"
        ),
    })
    report = {}
    _apply(tmp_path, defaults=defaults, report=report)

    assert report["merged"] == ["06-experts/registry.yaml"]
    text = mount.read_text(encoding="utf-8")
    assert "hand-made" in text  # 人加的还在
    assert "改过名字也不该覆盖" not in text  # 已有条目不被镜像覆盖
    assert "topic-strategist" in text and "release-steward" in text
    # 幂等：再跑一次没有要补的
    report2 = {}
    _apply(tmp_path, defaults=defaults, report=report2)
    assert report2["merged"] == []

