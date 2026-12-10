"""The web app's files, read as text: what must agree between them."""
import os
import re
import unittest

import helpers

WEB_DIR = os.path.join(helpers.REPO, 'web')


def read(*parts):
    with open(os.path.join(WEB_DIR, *parts), encoding='utf-8') as handle:
        return handle.read()


class Build(unittest.TestCase):
    def test_every_file_is_asked_for_at_the_build_the_app_says_it_is(self):
        # update.js reloads the app when index.html names another build than the one running
        build = re.search(r"^const BUILD = '([^']+)'", read('app', 'app.js'), re.MULTILINE).group(1)
        versions = set(re.findall(r'\?v=([^"\'&\s]+)', read('index.html')))
        self.assertEqual(versions, {build})

    def test_every_module_is_in_the_import_map(self):
        page = read('index.html')
        for name in sorted(os.listdir(os.path.join(WEB_DIR, 'app'))):
            if name.endswith('.js'):
                self.assertIn(f'"./app/{name}"', page, name)


if __name__ == '__main__':
    unittest.main()
