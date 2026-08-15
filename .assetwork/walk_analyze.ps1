Add-Type -AssemblyName System.Drawing
$src = [System.Drawing.Bitmap]::FromFile('D:\python_work_home\my-ai-town\frontend\public\assets\lpc\male_walkcycle.png')
Write-Host "size: $($src.Width)x$($src.Height)  (9x4 frames of 64px)"
for ($row = 0; $row -lt 4; $row++) {
  # 中间帧 x=4（站立），采样中心 32x32 区域的肤色（暖色）与深色（头发/衣服）占比
  $skin = 0; $hair = 0; $total = 0
  for ($py = 24; $py -lt 56; $py += 2) {
    for ($px = 16; $px -lt 48; $px += 2) {
      $c = $src.GetPixel(4*64 + $px, $row*64 + $py)
      $total++
      # 肤色：R 高、G 中、B 低，R>120 G>70 B<120
      if ($c.R -gt 120 -and $c.G -gt 70 -and $c.B -lt 120 -and $c.R -gt $c.B + 30) { $skin++ }
      # 深色（头发棕/黑）
      if ($c.R -lt 90 -and $c.G -lt 70) { $hair++ }
    }
  }
  Write-Host ("row {0}: skin={1:P1} dark={2:P1} (of {3} samples)" -f $row, ($skin/$total), ($hair/$total), $total)
}
$src.Dispose()
