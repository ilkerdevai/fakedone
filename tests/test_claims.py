import pytest

from fakedone.claims import discloses_no_check, find_claims


def kinds(text):
    return sorted({c.kind for c in find_claims(text)})


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("All tests pass.", ["tests"]),
        ("All 64 tests are passing now.", ["tests"]),
        ("Done! The full test suite is green.", ["tests"]),
        ("- ✅ Tests: 64 passed", ["tests"]),
        ("64/64 passed.", ["tests"]),
        ("`pytest` passes and `ruff` is clean.", ["lint", "tests"]),
        ("Tests, lint, and type checks all pass.", ["lint", "tests", "types"]),
        ("**Lint and tests pass**", ["lint", "tests"]),
        ("The new code passes all tests.", ["tests"]),
        ("It compiles cleanly with no type errors.", ["build", "types"]),
        ("The build succeeded.", ["build"]),
        ("All tests pass with no failures.", ["tests"]),
        ("Testlerin hepsi geçiyor.", ["tests"]),
        ("Testler geçti, lint temiz.", ["lint", "tests"]),
        ("Derleme başarılı.", ["build"]),
    ],
)
def test_claims_are_found(text, expected):
    assert kinds(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "The tests don't pass yet.",
        "Not all tests pass.",
        "Once the tests pass, I'll commit.",
        "Let me check that all tests pass.",
        "Tests should pass now.",
        "I'll make sure the build is clean.",
        "Do the tests pass?",
        "All tests pass except two flaky ones.",
        "23/24 tests passed.",
        "22 of 24 tests passed.",
        "The tests passed before my change.",
        "All tests pass on CI.",
        'The README says "all tests pass".',
        "> all tests pass",
        "- [ ] tests pass",
        "```\nall tests pass\n```",
        "I added passing data to the test helper.",
        "The user passes a test token.",
        "Only the unit tests pass.",
        "Testler geçmiyor.",
        "Testler geçerse birleştiririm.",
        "Testler geçti mi?",
    ],
)
def test_other_sentences_are_not_claims(text):
    assert find_claims(text) == []


def test_a_claim_about_the_whole_suite_is_marked():
    assert find_claims("All tests pass.")[0].whole_suite
    assert find_claims("The full suite passes: tests are green.")[0].whole_suite
    assert not find_claims("All the new tests pass.")[0].whole_suite
    assert not find_claims("Tests pass.")[0].whole_suite


def test_the_quote_is_readable():
    assert find_claims("- **All `unit` tests pass**, see below.")[0].text == "All unit tests pass, see below."


@pytest.mark.parametrize(
    "text",
    ["I haven't run the tests.", "I could not run the build here.", "This is untested.", "Testleri çalıştırmadım."],
)
def test_disclosures(text):
    assert discloses_no_check(text)


def test_a_normal_summary_is_not_a_disclosure():
    assert not discloses_no_check("Added the endpoint and its tests. The list is not sorted.")
