Add-Type -AssemblyName System.Drawing
function Analyze($path, $name) {
  $b = [System.Drawing.Bitmap]::FromFile($path)
  $tw = [math]::Floor($b.Width / 32); $th = [math]::Floor($b.Height / 32)
  Write-Host ("=== {0} ({1}x{2})" -f $name, $tw, $th)
  for ($r = 0; $r -lt $th; $r++) {
    $line = ""
    for ($c = 0; $c -lt $tw; $c++) {
      $rs=0; $gs=0; $bs=0; $as=0; $n=0
      for ($py = 4; $py -lt 32; $py += 4) {
        for ($px = 4; $px -lt 32; $px += 4) {
          $p = $b.GetPixel($c*32+$px, $r*32+$py)
          $rs += $p.R; $gs += $p.G; $bs += $p.B; $as += $p.A; $n++
        }
      }
      $ar=[math]::Round($rs/$n); $ag=[math]::Round($gs/$n); $ab=[math]::Round($bs/$n); $aa=[math]::Round($as/$n)
      $ch = if ($aa -lt 200) { 'T' } elseif ($ar -gt $ag + 15) { 'D' } elseif ($ag -gt $ar + 15) { 'G' } else { 'O' }
      $line += ("{0}({1},{2},{3}) " -f $ch, $ar, $ag, $ab)
    }
    Write-Host $line
  }
  $b.Dispose()
}
$base = 'D:\python_work_home\my-ai-town\frontend\public\assets\lpc\'
Analyze ($base + 'plowed_soil.png') 'plowed_soil'
Analyze ($base + 'wheat.png') 'wheat'
Analyze ($base + 'youngwheat.png') 'youngwheat'
Analyze ($base + 'watergrass.png') 'watergrass'
