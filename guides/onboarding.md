# Onboarding an Instance and Maintaining the Packages

This repository offers the same entities in two forms.

| ZIP | Contains | EspoCRM |
|---|---|---|
| [extension.zip](../extension.zip) | The full template | 10.0+ |
| [packages/insight.zip](../packages/insight.zip) | `CInsight` | 9.0+ |
| [packages/coding-framework.zip](../packages/coding-framework.zip) | `CCodingLevel1`, `CCodingLevel2`, `CCodingLevel3` | 9.0+ |
| [packages/community-meeting.zip](../packages/community-meeting.zip) | `CCommunityMeetingData` | 9.0+ |
| [packages/admin-levels.zip](../packages/admin-levels.zip) | `CAdminlevel1`, `CAdminLevel2`, `CAdminLevel3` | 9.0+ |

The packages have English labels only. They contain no records, no flowcharts, no
secrets and no links to feedback: you add those per instance.

## Choose a route

- **Route A, empty instance:** install `extension.zip` and follow the [README](../README.md#installation).
  Everything is already linked. Do **not** install the packages as well.
- **Route B, instance that already has its own feedback entity:** install only the
  packages for what is missing, then connect them as described below.

Installation stops with a message, and changes nothing, if an entity with the same name already exists.

## Route B step by step

1. Make a backup of the database and custom files. Try it on a test instance first.
2. Upload each ZIP you need at **Administration ▸ Extensions**. The order does not matter.
3. Give the roles access to the new entities and add them to the navbar.
4. [Connect the entities](#connect-the-entities) to the instance's own feedback entity.
5. Create or import the levels and codes, [Level 1 first](cascading-select.md#creating-or-importing-hierarchy-records-required).
6. For AI features, follow [Using QFA flowcharts on other instances](https://github.com/rodekruis/qualitative-feedback-analysis/blob/main/docs/integrations/espo-crm-other-instances.md#onboarding-an-instance).
   The flowcharts need the Advanced Pack and EspoCRM 9.2.3 or higher.
7. Test with made-up records before real use.

### Connect the entities

Create these in **Entity Manager ▸ (entity) ▸ Relationships**. "Feedback" is the
instance's own feedback entity, whatever its name is. Create only the rows you need.

| Create from | Type | To | Link name | Reverse link name |
|---|---|---|---|---|
| Insight | Many-to-Many | Feedback | `feedbackDatas` | `insights` |
| Insight | Many-to-Many | Community Meeting | `communityMeetingDatas` | `insights` |
| Feedback | Many-to-One | Coding Level 1, 2, 3 | `codingLevel1`, `codingLevel2`, `codingLevel3` | `feedbackDatas` |
| Feedback | Many-to-One | Admin Level 1, 2, 3 | `adminLevel1`, `adminLevel2`, `adminLevel3` | `feedbackDatas` |
| Community Meeting | Many-to-One | Admin Level 1, 2, 3 | `adminLevel1`, `adminLevel2`, `adminLevel3` | `communityMeetingDatas` |

- For the Insight links, turn on **Link Multiple Field** on the Insight side.
- Check the saved link names: flowcharts and pickers use them. If EspoCRM puts a `c`
  in front (`cFeedbackDatas`), add `'customPrefixDisabled' => true,` to
  `data/config.php`, create the links, then remove that line again.
- Add the new fields to the layouts. On Insight, show each picker only when
  `modelResponse` is empty **and** `dataSourceType` contains its source (`feedback` or
  `community_meeting`), and make it read-only after create.
- Use Insight's full create form. The small one lacks required fields.

### Cascading pickers

To let a lower level show only the children of the chosen higher level, **merge** this into
`custom/Espo/Custom/Resources/metadata/clientDefs/<feedback entity>.json` and clear the
cache. Do not replace the file: without its other content the entity's pages return 404.

```json
{
    "relationshipPanels": {
        "codingLevel2": {"selectHandler": "custom:handlers/qfa-coding-framework/coding-level2-by-level1"},
        "codingLevel3": {"selectHandler": "custom:handlers/qfa-coding-framework/coding-level3-by-level1-and-2"},
        "adminLevel2": {"selectHandler": "custom:handlers/feedback-admin-levels/admin-level2-by-level1"},
        "adminLevel3": {"selectHandler": "custom:handlers/feedback-admin-levels/admin-level3-by-level1-and-2"}
    }
}
```

Leave out the lines of a package you did not install.

## Upgrade or remove a package

Upgrade by uploading the newer ZIP. Do not uninstall first.

Before an upgrade **or** a removal, EspoCRM refuses to continue until you have:

- removed fields that point to the package's entities from **other** entities' layouts,
  including Layout Sets, and removed the `selectHandler` lines above. Keep the fields and relationships;
- deactivated the flowcharts and workflows that use the package's entities, and let
  running processes finish.

Put these back after an upgrade.

Removal keeps all records and links in the database. The screens come back when you
install the package again. After a removal, do **not** run a hard rebuild: it can delete
the kept columns. Keep `data/*-retention.json`, which the reinstall needs.

## Maintainer: publish a change

Do this only when dev2 has a change that other instances need. There is no schedule.

1. Change and test it in dev2.
2. Export dev2's customizations in **Administration ▸ Entity Manager ▸ Export**, with a
   higher version number than in [extension/manifest.json](../extension/manifest.json).
3. On a new branch, run:

   ```
   python tools/sync-export.py path/to/custom-x.y.z.zip
   python tools/build-packages.py
   ```

   The first command updates `extension/` and leaves out test entities (`CTEST...`).
   The second one names each package that changed: raise the version in that package's
   `packages/<name>/manifest.json` and run it again.
4. Review the changes. **This repository is public:** no secrets, personal data or
   internal addresses.
5. Open a pull request without the ZIPs (`git restore packages/*.zip`). After the merge,
   GitHub builds and commits all ZIPs.
6. Upload the new ZIP on the instances that need it. Instances do not update themselves.

A change to a link or entity that a package leaves out can fail with "not packaged": add the
link to `removedLinks` in that package's `package.json`.
