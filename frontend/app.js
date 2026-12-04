const defaults = {LIMIT_BAL: 200000, SEX: 2, EDUCATION: 2, MARRIAGE: 1, AGE: 35};
const fields = document.querySelector('#features');
const result = document.querySelector('#result');
const form = document.querySelector('#form');
let featureNames = [];

async function loadSchema() {
  const response = await fetch('/api/schema');
  if (!response.ok) throw new Error('Не удалось получить схему');
  featureNames = (await response.json()).features;
  for (const name of featureNames) {
    const label = document.createElement('label');
    label.textContent = name;
    const input = document.createElement('input');
    input.type = 'number';
    input.step = 'any';
    input.required = true;
    input.name = name;
    input.value = defaults[name] ?? (name.startsWith('BILL') ? 30000 : name.startsWith('PAY_AMT') ? 5000 : 0);
    label.append(input);
    fields.append(label);
  }
}

form.addEventListener('submit', async event => {
  event.preventDefault();
  if (!featureNames.length) return;
  const features = Object.fromEntries(featureNames.map(name => [name, Number(form.elements[name].value)]));
  try {
    const response = await fetch('/api/predict', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-API-Key': document.querySelector('#key').value},
      body: JSON.stringify({customer_key: document.querySelector('#customer').value, features})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(JSON.stringify(data.detail));
    result.textContent = `Вероятность дефолта: ${(data.probability * 100).toFixed(2)}%\nМодель: ${data.version}\nГруппа: ${data.arm}\nRequest ID: ${data.request_id}`;
  } catch (error) {
    result.textContent = `Ошибка: ${error.message}`;
  }
});
loadSchema().catch(error => {result.textContent = error.message;});
