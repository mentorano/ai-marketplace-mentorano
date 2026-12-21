#!/usr/bin/env bash
# Run every test suite in this marketplace.
#
# BB_COLLECT=<path> runs the branch-board suite against another copy of the
# collector. That is how those tests were shown to be red before the fixes landed.
set -euo pipefail
cd "$(dirname "$0")"

# The narrated-video suites mix audio through numpy and skip without it, so a
# python3 without numpy still reports OK. Re-run under uv with numpy then;
# RUN_TESTS_UV stops the re-run from looping.
if ! python3 -c 'import numpy' 2> /dev/null; then
  if [ -n "${RUN_TESTS_UV:-}" ]; then
    echo "run-tests: still no numpy under uv, the numpy video tests will skip" >&2
  elif command -v uv > /dev/null; then
    echo "run-tests: python3 has no numpy, re-running under uv run --no-project --with numpy"
    RUN_TESTS_UV=1 exec uv run --no-project --with numpy "./$(basename "$0")" "$@"
  else
    echo "run-tests: python3 has no numpy and uv is missing, the numpy video tests will skip; fix: install uv, or run python3 -m pip install numpy" >&2
  fi
fi

# The clean-code TypeScript tests measure through the repo's own typescript
# package (package.json). Install it once; without npm those tests skip.
if [ -f package.json ] && [ ! -d node_modules/typescript ] && command -v npm > /dev/null; then
  mkdir -p tmp/claude-logs
  npm_log="tmp/claude-logs/npm-ci-$(date +%Y%m%d-%H%M%S).log"
  echo "run-tests: installing test dependencies (npm ci), log: $npm_log"
  npm ci > "$npm_log" 2>&1 || echo "run-tests: npm ci failed, see $npm_log; the TypeScript tests will skip"
fi

# The clean-code Kotlin, Swift, Java and shell tests parse through tree-sitter. Each grammar
# and the core install once into tmp/clean-code-cache (CLEAN_CODE_TEST_GRAMMAR_CACHE moves it), the cache the tests read; without
# network access those tests skip.
mkdir -p tmp/claude-logs
grammar_log="tmp/claude-logs/clean-code-grammars-$(date +%Y%m%d-%H%M%S).log"
if CLEAN_CODE_CACHE_DIR="${CLEAN_CODE_TEST_GRAMMAR_CACHE:-tmp/clean-code-cache}" python3 -c '
import sys
sys.path.insert(0, "plugins/clean-code/skills/clean-code")
import grammars
failed = []
for name in grammars.GRAMMARS:
    try:
        grammars.language(name)
    except grammars.MeasureError as exc:
        failed.append(name)
        print(exc)
sys.exit(1 if failed else 0)
' > "$grammar_log" 2>&1; then
  rm -f "$grammar_log"
else
  echo "run-tests: the tree-sitter install failed, see $grammar_log; the Kotlin, Swift, Java and shell tests will skip"
fi

python3 tests/test_collect.py "$@"
python3 tests/test_pipeline.py "$@"
python3 tests/test_measure.py "$@"
python3 tests/test_measure_js.py "$@"
python3 tests/test_measure_kotlin_swift.py "$@"
python3 tests/test_measure_java_shell.py "$@"
python3 tests/test_typescript_cache.py "$@"
python3 tests/test_boundaries.py "$@"
python3 tests/test_revisions.py "$@"
python3 tests/test_skills.py "$@"
python3 tests/test_bg_claude_rc.py "$@"
python3 tests/test_bgm_stress.py "$@"
python3 tests/test_captain_skill.py "$@"
python3 tests/test_new_session_tab.py "$@"
python3 tests/test_share_artifact.py "$@"
python3 tests/test_captain_handoff.py "$@"
python3 tests/test_self_review.py "$@"
python3 tests/test_self_review_hooks.py "$@"
python3 tests/test_superpowers_copies.py "$@"
python3 tests/test_captain_auto_base.py "$@"
python3 tests/test_captain_cleanup.py "$@"
python3 tests/test_captain_archive_sessions.py "$@"
python3 tests/test_captain_memory.py "$@"
python3 tests/test_captain_parallel.py "$@"
python3 tests/test_captain_todo.py "$@"
python3 tests/test_captain_run_end.py "$@"
python3 tests/test_captain_cowboy.py "$@"
python3 tests/test_review_page.py "$@"
python3 tests/test_review_page_server.py "$@"
python3 tests/test_review_page_ui.py "$@"
python3 tests/test_3amigos.py "$@"
python3 tests/test_3amigos_config.py "$@"
python3 tests/test_3amigos_fill.py "$@"
python3 tests/test_3amigos_gemini.py "$@"
python3 tests/test_project_memory.py "$@"
python3 tests/test_cost_labels.py "$@"
python3 tests/test_tutorial_video_tts.py "$@"
python3 tests/test_tutorial_video_assemble.py "$@"
python3 tests/test_narrated_video_mix.py "$@"
python3 tests/test_pitch_video_storyboard.py "$@"
python3 tests/test_pitch_video_build.py "$@"
python3 tests/test_pitch_video_check.py "$@"
python3 tests/test_film_lint.py "$@"
python3 tests/test_narrated_video_stress.py "$@"
python3 tests/test_narrated_video_bgm.py "$@"
python3 tests/test_pitch_video_record_source.py "$@"
python3 tests/test_pitch_video_render_scene.py "$@"
python3 tests/test_video_review_manifest.py "$@"
python3 tests/test_video_review_ui.py "$@"
python3 tests/test_video_review_store.py "$@"
python3 tests/test_video_review_server.py "$@"
