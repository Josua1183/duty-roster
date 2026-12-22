from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.test import Client, RequestFactory, SimpleTestCase, override_settings

from apps.common.context_processors import tailwind_cdn_fallback


class TailwindCdnFallbackTests(SimpleTestCase):
    def test_login_html_loads_cdn_before_configured_primary_palette(self):
        with TemporaryDirectory() as temp_dir:
            with override_settings(BASE_DIR=Path(temp_dir), DEBUG=True):
                response = Client().get('/')

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        cdn_script = '<script src="https://cdn.tailwindcss.com/3.4.17"></script>'
        cdn_script_end = html.index(cdn_script) + len(cdn_script)
        config_index = html.index('tailwind.config =')
        config_script_start = html.rfind('<script>', cdn_script_end, config_index)

        self.assertTrue(config_script_start > cdn_script_end)
        self.assertFalse(html[cdn_script_end:config_script_start].strip())
        self.assertIn(f"500: '{settings.BRAND_COLOR_500}'", html[config_index:])
        self.assertIn(f"600: '{settings.BRAND_COLOR_600}'", html[config_index:])

    def test_fallback_is_only_enabled_in_debug_without_app_css(self):
        request = RequestFactory().get('/')
        with TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            css_path = base_dir / 'static' / 'css' / 'app.css'

            with override_settings(BASE_DIR=base_dir, DEBUG=True):
                self.assertTrue(tailwind_cdn_fallback(request)['tailwind_cdn_fallback'])

                css_path.parent.mkdir(parents=True)
                css_path.touch()
                self.assertFalse(tailwind_cdn_fallback(request)['tailwind_cdn_fallback'])

                css_path.unlink()
                with override_settings(DEBUG=False):
                    self.assertFalse(tailwind_cdn_fallback(request)['tailwind_cdn_fallback'])