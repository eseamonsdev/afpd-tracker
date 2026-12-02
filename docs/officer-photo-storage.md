# Officer photo storage

Primary profile portraits stay at the root of `officer-photos/` in the
`afpd-public-media` R2 bucket, with stable names such as
`jaclyn-g-strong-photo.jpg`. Officer profile pages continue to link to those
originals.

Generated 96 × 96 WebP images go in `officer-photos/thumbnails/`, for example
`jaclyn-g-strong-thumbnail.webp`. The
`Generate officer photo thumbnails` GitHub Actions workflow scans only
root-level `*-photo.jpg`, `*-photo.jpeg`, `*-photo.png`, and
`*-photo.webp` objects. It skips unchanged sources, replaces a thumbnail when
its portrait changes, and verifies each upload by reading it back. Run the
workflow on staging after adding photos, or wait for its daily schedule once
the workflow is on the default branch. Changes to the workflow or script on
staging also run it automatically.

Individual gallery photographs belong under
`officer-media/<officer-slug>/photos/`, with descriptive filenames and source
information recorded on the relevant profile. A historical name may be used
in the filename, while the folder uses the officer's stable profile slug.

Shared group photographs belong under `officer-photos/group/`, for example
`afpd-four-officers-formal-uniform.png`. Each relevant profile references the
same object rather than uploading duplicate copies. Both gallery paths are
served by the website Worker and are excluded from thumbnail generation.
