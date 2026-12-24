# 安全政策 · Security Policy

## 支持的版本

只有最新发布版本接受安全修复。报告问题前请先升级到最新 release 再确认。

| 版本 | 支持 |
| --- | --- |
| 最新 release | ✅ |
| 更早版本 | ❌ |

## 报告漏洞

请**不要**在公开 issue 中披露安全漏洞，尤其是可能导致相机变砖、绕过固件校验或任意代码执行的细节。

优先使用 GitHub 的私下漏洞报告：仓库页面 **Security → Report a vulnerability**（Private Vulnerability Reporting）。如果该入口不可用，请先开一个不含技术细节的 issue 说明「有安全问题需要私下沟通」，维护者会跟进。

报告时请尽量包含：

- 受影响的版本（固件扩展版本、加载器版本、卡文件版本）；
- 复现条件与步骤；
- 影响范围（例如是否需要物理接触相机/SD 卡）；
- 你是否已在实机上验证。

## 响应预期

这是一个业余维护的开源项目，不承诺固定响应时间。维护者会尽量在数天内确认收到报告，评估后与报告者商定修复与披露节奏；在修复发布前请不要公开细节。

## 范围说明

本项目是尼康 Z30 的非官方固件扩展，与尼康公司无关。原厂固件本身的漏洞请报告给尼康。

---

## Supported versions

Only the latest release receives security fixes. Please upgrade before reporting.

## Reporting a vulnerability

Please do **not** disclose security vulnerabilities in public issues, especially details that could brick a camera, bypass firmware checks, or allow arbitrary code execution.

Use GitHub Private Vulnerability Reporting first: **Security → Report a vulnerability** on the repository page. If that entry point is unavailable, open an issue without technical details saying you need a private channel, and a maintainer will follow up.

Include the affected versions (extension, loader, and card file), reproduction steps, impact (e.g. whether physical access is required), and whether you verified it on real hardware.

This is a spare-time open-source project; no fixed response time is promised. Maintainers will try to acknowledge reports within a few days and coordinate fix and disclosure with the reporter. Please do not publish details before a fix is released.

This project is an unofficial firmware extension for the Nikon Z30 and is not affiliated with Nikon. Report stock-firmware vulnerabilities to Nikon.
