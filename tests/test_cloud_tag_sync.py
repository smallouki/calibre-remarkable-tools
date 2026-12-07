import unittest

from remarkable_tools.calibre_tag_sync import apply_calibre_tags
from remarkable_tools.core.tag_sync import BookLink, plan_tags


LINK = BookLink('library', 1, 'book', 'folder', 'document')


def inventory(*tags, revision='revision', folder='folder'):
    return {'schema_version': 1, 'root_folder_id': folder, 'documents': [
        {'cloud_id': 'document', 'cloud_revision': revision, 'scope': 'active', 'format': 'epub',
         'tags': list(tags)}
    ]}


class CalibreCache:
    library_id = 'library'

    def __init__(self, tags):
        self.tags = tuple(tags)
        self.writes = 0

    def field_for(self, field, book_id):
        assert book_id == 1
        return {'uuid': 'book', 'tags': self.tags}[field]

    def set_field(self, field, values):
        assert field == 'tags'
        self.tags = values[1]
        self.writes += 1


class CloudTagSyncTests(unittest.TestCase):
    def test_plans_both_directions_and_reports_removals_without_restoring_them(self):
        plan = plan_tags(LINK, ['Calibre', 'Existing', 'Removed remotely'],
                         inventory('Cloud', 'existing', 'Removed locally'),
                         ['Existing', 'Removed locally', 'Removed remotely'])
        self.assertEqual(plan.to_calibre, ('Cloud',))
        self.assertEqual(plan.to_cloud, ('Calibre',))
        self.assertEqual(plan.removed_in_calibre, ('Removed locally',))
        self.assertEqual(plan.removed_in_cloud, ('Removed remotely',))

    def test_reports_unsupported_tags_and_refuses_other_folder(self):
        plan = plan_tags(LINK, ['x' * 21], inventory('A,B'), [])
        self.assertEqual(plan.unsupported_in_cloud, ('x' * 21,))
        self.assertEqual(plan.unsupported_in_calibre, ('A,B',))
        self.assertEqual((plan.to_cloud, plan.to_calibre), ((), ()))
        with self.assertRaisesRegex(ValueError, 'Ordner'):
            plan_tags(LINK, [], inventory(folder='unrelated'), [])

    def test_apply_requires_fresh_revision_and_local_values_and_is_repeatable(self):
        snapshot = inventory('Cloud')
        plan = plan_tags(LINK, ['Local'], snapshot, [])
        cache = CalibreCache(['Local'])
        with self.assertRaisesRegex(ValueError, 'Cloud-Dokument'):
            apply_calibre_tags(cache, plan, inventory('Cloud', revision='newer'))
        changed_cache = CalibreCache(['Edited'])
        with self.assertRaisesRegex(ValueError, 'Calibre-Tags'):
            apply_calibre_tags(changed_cache, plan, snapshot)
        self.assertEqual(changed_cache.writes, 0)
        self.assertTrue(apply_calibre_tags(cache, plan, snapshot))
        self.assertFalse(apply_calibre_tags(cache, plan, snapshot))
        self.assertEqual(cache.writes, 1)
        self.assertEqual(cache.tags, ('Local', 'Cloud'))
