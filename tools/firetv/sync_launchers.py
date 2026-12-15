#!/usr/bin/env python3
"""
sync_launchers.py - Synchronize upstream launcher code to Fire TV targets.

Propagates changes from upstream `launcher/` to:
  - `launcher-kara/` (Fire OS 7 / API 28)
  - `launcher-mantis/` (Fire OS 6 / API 25 with desugaring)

Syncs `app/src/main`, `app/src/test`, Gradle config, and Gradle wrapper,
pruning files removed upstream and verifying Fire TV patches are intact.
"""

import os
import shutil
import re

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC_LAUNCHER = os.path.join(REPO_ROOT, "launcher")
KARA_LAUNCHER = os.path.join(REPO_ROOT, "launcher-kara")
MANTIS_LAUNCHER = os.path.join(REPO_ROOT, "launcher-mantis")

BOOTANIM_METHOD = """    private void dismissFireTvBootAnimation() {
        try {
            android.provider.Settings.Secure.putInt(getContentResolver(), "bootanim.real_home_ready", 1);
        } catch (Throwable ignored) {
        }
    }
"""

def sync_tree(src_dir, dst_dir):
    """Mirror src_dir into dst_dir, copying updates and pruning deleted files."""
    if not os.path.exists(src_dir):
        return
    os.makedirs(dst_dir, exist_ok=True)

    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in {".gradle", "build"}]
        rel_path = os.path.relpath(root, src_dir)
        target_dir = os.path.join(dst_dir, rel_path)
        os.makedirs(target_dir, exist_ok=True)
        for f in files:
            shutil.copy2(os.path.join(root, f), os.path.join(target_dir, f))

    # Remove files/dirs in dst_dir that were deleted from src_dir
    for root, dirs, files in os.walk(dst_dir, topdown=False):
        rel_path = os.path.relpath(root, dst_dir)
        src_equiv_dir = os.path.join(src_dir, rel_path)
        for f in files:
            if not os.path.exists(os.path.join(src_equiv_dir, f)):
                os.remove(os.path.join(root, f))
        for d in dirs:
            dst_sub = os.path.join(root, d)
            if not os.path.exists(os.path.join(src_equiv_dir, d)):
                shutil.rmtree(dst_sub)

def sync_gradle_files(src_root, dst_root):
    """Sync Gradle build configuration and wrapper files from upstream launcher."""
    for rel in (
        os.path.join("app", "build.gradle"),
        os.path.join("app", "proguard-rules.pro"),
        os.path.join("app", "lint.xml"),
        "build.gradle",
        "gradle.properties",
        "settings.gradle",
        "gradlew",
        "gradlew.bat",
        os.path.join("gradle", "wrapper", "gradle-wrapper.jar"),
        os.path.join("gradle", "wrapper", "gradle-wrapper.properties"),
    ):
        src_file = os.path.join(src_root, rel)
        dst_file = os.path.join(dst_root, rel)
        if os.path.exists(src_file):
            os.makedirs(os.path.dirname(dst_file), exist_ok=True)
            shutil.copy2(src_file, dst_file)

def patch_config_xml(config_path):
    with open(config_path, "r", encoding="utf-8") as f:
        content = f.read()
    new_content, count = re.subn(
        r'<bool name="show_inputs_pill">\s*true\s*</bool>',
        '<bool name="show_inputs_pill">false</bool>',
        content
    )
    if '<bool name="show_inputs_pill">false</bool>' not in new_content:
        raise RuntimeError(f"Failed to disable show_inputs_pill in {config_path} (matched {count})")
    with open(config_path, "w", encoding="utf-8") as f:
        f.write(new_content)

def patch_main_activity(activity_path, is_mantis=False):
    with open(activity_path, "r", encoding="utf-8") as f:
        content = f.read()

    # 1. Add dismissFireTvBootAnimation method if not present
    if "dismissFireTvBootAnimation()" not in content:
        insert_marker = "    private String clockFormat"
        if insert_marker in content:
            content = content.replace(insert_marker, BOOTANIM_METHOD + "\n" + insert_marker, 1)
        elif "protected void onCreate(" in content:
            content = content.replace("protected void onCreate(", BOOTANIM_METHOD + "\n    @Override\n    protected void onCreate(", 1)
        else:
            raise RuntimeError(f"Could not find insertion point for dismissFireTvBootAnimation in {activity_path}")

    # 2. Inject call in onCreate
    if "dismissFireTvBootAnimation();" not in content.split("onCreate(")[1].split("}")[0]:
        content, count = re.subn(
            r'(protected void onCreate\(Bundle [^\)]+\)\s*\{\s*super\.onCreate\([^\)]+\);)',
            r'\1\n        dismissFireTvBootAnimation();',
            content,
            count=1
        )
        if count == 0:
            raise RuntimeError(f"Failed to inject dismissFireTvBootAnimation() in onCreate of {activity_path}")

    # 3. Inject call in onResume
    if "onResume(" in content:
        resume_block = content.split("onResume()")[1].split("}")[0]
        if "dismissFireTvBootAnimation();" not in resume_block:
            content, count = re.subn(
                r'(protected void onResume\(\)\s*\{\s*super\.onResume\(\);)',
                r'\1\n        dismissFireTvBootAnimation();',
                content,
                count=1
            )
            if count == 0:
                raise RuntimeError(f"Failed to inject dismissFireTvBootAnimation() in onResume of {activity_path}")

    # 4. If mantis (API 25), add guards for getChangedPackages
    if is_mantis:
        if "if (Build.VERSION.SDK_INT < 26) return false;" not in content:
            content, count = re.subn(
                r'(private boolean packagesChangedSinceRebuild\(\)\s*\{)',
                r'\1\n        if (Build.VERSION.SDK_INT < 26) return false;',
                content,
                count=1
            )
            if count == 0:
                raise RuntimeError(f"Failed to guard packagesChangedSinceRebuild() in {activity_path}")
        if "if (Build.VERSION.SDK_INT < 26) return since;" not in content:
            content, count = re.subn(
                r'(private int currentPackageSequence\(int since\)\s*\{)',
                r'\1\n        if (Build.VERSION.SDK_INT < 26) return since;',
                content,
                count=1
            )
            if count == 0:
                raise RuntimeError(f"Failed to guard currentPackageSequence() in {activity_path}")

    with open(activity_path, "w", encoding="utf-8") as f:
        f.write(content)

def patch_kara_gradle(gradle_path):
    with open(gradle_path, "r", encoding="utf-8") as f:
        content = f.read()

    content, count = re.subn(r'minSdk\s+\d+', 'minSdk 28', content)
    if count == 0 or 'minSdk 28' not in content:
        raise RuntimeError(f"Failed to set minSdk 28 in {gradle_path}")

    flavor_pattern = r'flavorDimensions\s+"formFactor"\s+productFlavors\s*\{[^}]*tv\s*\{[^}]*\}\s*box\s*\{[^}]*\}\s*\}'
    content = re.sub(flavor_pattern, '', content, flags=re.DOTALL)

    with open(gradle_path, "w", encoding="utf-8") as f:
        f.write(content)

def patch_mantis_gradle(gradle_path):
    with open(gradle_path, "r", encoding="utf-8") as f:
        content = f.read()

    content, count = re.subn(r'minSdk\s+\d+', 'minSdk 25', content)
    if count == 0 or 'minSdk 25' not in content:
        raise RuntimeError(f"Failed to set minSdk 25 in {gradle_path}")

    flavor_pattern = r'flavorDimensions\s+"formFactor"\s+productFlavors\s*\{[^}]*tv\s*\{[^}]*\}\s*box\s*\{[^}]*\}\s*\}'
    content = re.sub(flavor_pattern, '', content, flags=re.DOTALL)

    if "coreLibraryDesugaringEnabled true" not in content:
        content, count = re.subn(
            r'(compileOptions\s*\{)',
            r'\1\n        coreLibraryDesugaringEnabled true',
            content,
            count=1
        )
        if count == 0:
            raise RuntimeError(f"Failed to enable coreLibraryDesugaringEnabled in {gradle_path}")

    desugar_dep = '    coreLibraryDesugaring "com.android.tools:desugar_jdk_libs:2.0.4"'
    if desugar_dep not in content:
        content, count = re.subn(
            r'(dependencies\s*\{)',
            r'\1\n' + desugar_dep,
            content,
            count=1
        )
        if count == 0:
            raise RuntimeError(f"Failed to add coreLibraryDesugaring dependency in {gradle_path}")

    with open(gradle_path, "w", encoding="utf-8") as f:
        f.write(content)

def sync_target(dst_root, label, is_mantis):
    print(f"==> Syncing upstream launcher source to {label}...")
    sync_tree(os.path.join(SRC_LAUNCHER, "app", "src", "main"), os.path.join(dst_root, "app", "src", "main"))
    sync_tree(os.path.join(SRC_LAUNCHER, "app", "src", "test"), os.path.join(dst_root, "app", "src", "test"))
    sync_gradle_files(SRC_LAUNCHER, dst_root)
    patch_config_xml(os.path.join(dst_root, "app", "src", "main", "res", "values", "config.xml"))
    patch_main_activity(os.path.join(dst_root, "app", "src", "main", "java", "com", "gathin", "tvhome", "MainActivity.java"), is_mantis=is_mantis)
    if is_mantis:
        patch_mantis_gradle(os.path.join(dst_root, "app", "build.gradle"))
    else:
        patch_kara_gradle(os.path.join(dst_root, "app", "build.gradle"))
    print(f"    [OK] {label} updated.")

def main():
    sync_target(KARA_LAUNCHER, "launcher-kara", is_mantis=False)
    sync_target(MANTIS_LAUNCHER, "launcher-mantis", is_mantis=True)
    print("==> Upstream launcher synchronization complete!")

if __name__ == "__main__":
    main()
