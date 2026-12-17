from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import sync_playwright

axe = Axe()


def accessibility_test(page_url, pause_for_scripts_time=0, axe_context=None):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.goto(page_url)
        page.wait_for_timeout(pause_for_scripts_time)
        results = axe.run(page, context=axe_context)
        browser.close()

        print(f"Found {results.violations_count} violations for the page: {page_url}.")
        print(results.generate_report())

        assert results.violations_count == 0


def test_accessibility_of_homepage(server_url):
    accessibility_test(server_url)


def test_accessibility_of_about_page(server_url):
    accessibility_test(server_url + "/about")


def test_accessibility_of_dataset_index_page(server_url):
    accessibility_test(server_url + "/dataset")


def test_accessibility_of_dataset_page(server_url):
    accessibility_test(server_url + "/dataset/brownfield-site")


def test_accessibility_of_the_search_page(server_url):
    accessibility_test(server_url + "/entity", 1000)


def test_accessibility_of_the_entity_page(server_url):
    accessibility_test(server_url + "/entity/2")


def test_accessibility_of_the_map_page(server_url):
    """
    govuk-frontend's own Radios component (radios.mjs, syncConditionalRevealWithInputState)
    sets aria-expanded on the <input type="radio"> itself whenever it controls a
    conditional-reveal block - this is shipped, unmodified GOV.UK Design System
    behaviour (https://design-system.service.gov.uk/components/radios/conditional-reveal/),
    not something introduced by this page. axe correctly flags it as
    technically outside the ARIA spec for role=radio; excluded here rather than
    deviating from the standard component or disabling the rule page-wide.
    """
    axe_context = {"exclude": [".dl-map-controls-panel input[type='radio']"]}
    accessibility_test(server_url + "/map", axe_context=axe_context)


def test_accessibility_of_the_docs_page(server_url):
    accessibility_test(server_url + "/docs")


def test_accessibility_of_the_guidance_index_page(server_url):
    accessibility_test(server_url + "/guidance/")


def test_accessibility_of_the_guidance_intro_page(server_url):
    accessibility_test(server_url + "/guidance/introduction")


def test_accessibility_of_the_guidance_how_to_provide_data_page(server_url):
    accessibility_test(server_url + "/guidance/how-to-provide-data")


def test_accessibility_of_the_guidance_specifications_page(server_url):
    accessibility_test(server_url + "/guidance/specifications")


def test_accessibility_of_the_service_status_page(server_url):
    accessibility_test(server_url + "/service-status")


def test_accessibility_of_the_roadmap_page(server_url):
    accessibility_test(server_url + "/about/roadmap")


def test_accessibility_of_the_performance_page(server_url):
    accessibility_test(server_url + "/about/performance")


def test_accessibility_of_the_accessibility_statement_page(server_url):
    accessibility_test(server_url + "/accessibility-statement")


def test_accessibility_of_the_terms_and_conditions_page(server_url):
    accessibility_test(server_url + "/terms-and-conditions")


def test_accessibility_of_the_national_infrastructure_page(server_url):
    accessibility_test(server_url + "/infrastructure")
