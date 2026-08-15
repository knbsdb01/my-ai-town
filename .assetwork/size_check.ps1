Add-Type -AssemblyName System.Drawing
$base = 'D:\python_work_home\my-ai-town\frontend\public\assets\lpc\'
foreach ($n in @('plowed_soil.png','wheat.png','youngwheat.png','crops.png','tallgrass.png','plants.png','watergrass.png','farming_fishing.png','treetop.png','trunk.png','barrel.png','signs.png','country.png','house.png','bridges.png')) {
  $p = $base + $n
  if (Test-Path $p) {
    $b = [System.Drawing.Bitmap]::FromFile($p)
    Write-Host ("{0}: {1}x{2} ({3}x{4} tiles)" -f $n, $b.Width, $b.Height, ($b.Width/32), ($b.Height/32))
    $b.Dispose()
  } else { Write-Host ($n + ': MISSING') }
}
