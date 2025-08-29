import os
import streamlit as st
import pandas as pd
import numpy as np
import pdfplumber
import re
import plotly.express as px

st.set_page_config(page_title="Liquidation Factor Monte Carlo Simulator", layout="wide")
debug_mode = st.sidebar.checkbox("Enable Debug Mode (Show extracted text & parsed values)")

def find_value(text, label, pattern, critical=True, default=None):
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE | re.DOTALL) # Added re.DOTALL for multi-line search
    if not match:
        if critical:
            st.error(f"⛔ Critical value '{label}' not found in the PDF. Check formatting or update regex.")
            st.stop()
        else:
            st.warning(f"⚠️ Optional value '{label}' not found. Using default: {default}")
            return default
    try:
        value = match.group(1)
        value = re.sub(r'[^\d\.\-]', '', value) # Remove non-numeric, non-dot, non-hyphen characters (e.g., commas)
        return float(value)
    except ValueError:
        if critical:
            st.error(f"⛔ Failed to convert '{label}' value '{match.group(1)}' to number.")
            st.stop()
        else:
            st.warning(f"⚠️ Failed to parse '{label}', using default: {default}")
            return default

def find_bagasse_values(text):
    # Find the BAGASSE section and extract the first two numbers after it
    bagasse_section_match = re.search(r'BAGASSE\s*\n\s*([\d\.]+)\s*\n\s*([\d\.]+)', text, re.MULTILINE)
    if bagasse_section_match:
        bagasse_pct = float(bagasse_section_match.group(1))
        bagasse_pol = float(bagasse_section_match.group(2))
        return bagasse_pct, bagasse_pol
    
    # Fallback: If the above specific pattern fails, try the line-by-line approach
    lines = text.split('\n')
    bagasse_found = False
    bagasse_pct = None
    bagasse_pol = None
    for i, line in enumerate(lines):
        if 'BAGASSE' in line:
            bagasse_found = True
            # Look for the first two numbers on subsequent lines
            for j in range(i + 1, min(i + 5, len(lines))): # Search up to 4 lines after BAGASSE
                numbers = re.findall(r'(\d+\.\d+)', lines[j]) # Find all floats (e.g., 33.98, 1.45)
                if numbers:
                    if bagasse_pct is None:
                        bagasse_pct = float(numbers[0])
                    elif bagasse_pol is None:
                        bagasse_pol = float(numbers[0])
                        break # Found both, exit inner loop
            if bagasse_pct is not None and bagasse_pol is not None:
                return bagasse_pct, bagasse_pol
    
    st.error("⛔ Could not extract BAGASSE values. Check PDF format or regex patterns.")
    st.stop()

def find_pol_percent(text):
    # Look for % Polarization specifically within the CANE section
    # This pattern looks for "CANE", then any characters (including newlines) until "% Polarization"
    pol_match = re.search(r'CANE.*?% Polarization\s+([\d\.]+)', text, re.DOTALL | re.IGNORECASE)
    if pol_match:
        return float(pol_match.group(1))
    
    st.error("⛔ Could not extract %Pol in Cane. Check the 'CANE' section in the report.")
    st.stop()

def extract_weekly_data(pdf_file):
    with pdfplumber.open(pdf_file) as pdf:
        text = ""
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
        
        if debug_mode:
            st.subheader("Raw Extracted PDF Text (First 3000 chars)")
            st.text(text[:3000])
        
        # Extract values needed for Liquidation Factor
        bagasse_pct, bagasse_pol = find_bagasse_values(text)
        pol_percent = find_pol_percent(text)
        # Adjusted regex for Cane Tons to be more robust, allowing for optional space after "Gross Tons"
        cane_tons = find_value(text, "Cane Tons", r"Ground, Gross Tons\s*([\d,\.]+)")
        
        data = {
            "Cane_Tons": cane_tons,
            "Pol_Cane": pol_percent,
            "Bagasse_Pct": bagasse_pct,
            "Bagasse_Pol": bagasse_pol
        }

        if debug_mode:
            st.subheader("Parsed Values for Liquidation Factor")
            st.json(data)
        
        return data

def run_monte_carlo(inputs, n_runs=1000):
    """
    Calculate Liquidation Factor (LF) using Monte Carlo simulation
    LF = (Pol Extracted from Cane / Total Pol in Cane) × 100
    
    Higher LF = Better juice extraction efficiency
    Target LF: 95-97% for good mills
    """
    cane_tons = inputs["Cane_Tons"]
    
    # Add uncertainty to key parameters
    pol_cane = np.random.normal(inputs["Pol_Cane"], 0.2, n_runs)  # ±0.2% variation in pol
    bagasse_pct = np.random.normal(inputs["Bagasse_Pct"], 1.0, n_runs)  # ±1.0% variation in bagasse %
    bagasse_pol = np.random.normal(inputs["Bagasse_Pol"], 0.05, n_runs)  # ±0.05% variation in bagasse pol
    
    # Ensure values stay within reasonable bounds
    pol_cane = np.clip(pol_cane, 5, 15)  # Pol in cane typically 7-12%
    bagasse_pct = np.clip(bagasse_pct, 25, 40)  # Bagasse typically 28-35% of cane
    bagasse_pol = np.clip(bagasse_pol, 1, 3)  # Bagasse pol typically 1.5-2.5%
    
    # Calculate Liquidation Factor
    # Total pol available in cane
    total_pol_in_cane = cane_tons * (pol_cane / 100)
    
    # Pol lost in bagasse (not extracted)
    pol_lost_in_bagasse = cane_tons * (bagasse_pct / 100) * (bagasse_pol / 100)
    
    # Pol actually extracted from cane (liquidated)
    pol_extracted = total_pol_in_cane - pol_lost_in_bagasse
    
    # Liquidation Factor = (Extracted Pol / Total Pol in Cane) × 100
    lf_percent = (pol_extracted / total_pol_in_cane) * 100
    
    return lf_percent

st.title("Liquidation Factor (LF) Monte Carlo Simulator")
st.write("Upload your weekly factory statement PDFs to simulate Liquidation Factor with uncertainty.")

st.info("""
**About Liquidation Factor (LF):**
- Measures juice extraction efficiency from sugarcane
- LF = (Pol Extracted / Total Pol in Cane) × 100
- Higher LF = Better extraction (target: 95-97%)
- Lower LF = More sugar left in bagasse
""")

uploaded_files = st.file_uploader("Upload Weekly PDFs", type="pdf", accept_multiple_files=True)
n_runs = st.slider("Number of Monte Carlo runs", 100, 2000, 1000, step=100)

if uploaded_files:
    results = []
    simulated_data = []

    for file in uploaded_files:
        with st.spinner(f"Processing {file.name}..."):
            data = extract_weekly_data(file)
            lf_sim = run_monte_carlo(data, n_runs)
            week_name = file.name

            # Calculate statistics
            lf_median = np.median(lf_sim)
            lf_p5 = np.percentile(lf_sim, 5)
            lf_p95 = np.percentile(lf_sim, 95)
            lf_mean = np.mean(lf_sim)
            lf_std = np.std(lf_sim)

            results.append({
                "Week": week_name,
                "LF_Mean": lf_mean,
                "LF_Median": lf_median,
                "LF_P5": lf_p5,
                "LF_P95": lf_p95,
                "LF_StdDev": lf_std
            })

            # Store all simulation runs for detailed analysis
            for j, val in enumerate(lf_sim):
                simulated_data.append({
                    "Week": week_name,
                    "Simulation_Run": j + 1,
                    "LF": val
                })

    df_summary = pd.DataFrame(results)
    df_sim = pd.DataFrame(simulated_data)

    st.write("### Weekly Liquidation Factor Summary")
    
    # Color code the results based on performance
    def color_lf(val):
        if isinstance(val, (int, float)):
            if val >= 96:
                return 'background-color: #d4edda'  # Green - Excellent
            elif val >= 94:
                return 'background-color: #fff3cd'  # Yellow - Good
            else:
                return 'background-color: #f8d7da'  # Red - Needs improvement
        return '' # Default for non-numeric values
    
    styled_df = df_summary.style.applymap(color_lf, subset=['LF_Mean', 'LF_Median'])
    st.dataframe(styled_df, use_container_width=True)

    # Performance interpretation
    st.write("### Performance Interpretation")
    avg_lf = df_summary['LF_Median'].mean()
    if avg_lf >= 96:
        st.success(f"🎉 Excellent extraction efficiency! Average LF: {avg_lf:.2f}%")
    elif avg_lf >= 94:
        st.warning(f"👍 Good extraction efficiency. Average LF: {avg_lf:.2f}%")
    else:
        st.error(f"⚠️ Extraction efficiency needs improvement. Average LF: {avg_lf:.2f}%")

    # Visualization
    fig = px.line(
        df_summary, x="Week", y="LF_Median",
        error_y=df_summary["LF_P95"] - df_summary["LF_Median"],
        error_y_minus=df_summary["LF_Median"] - df_summary["LF_P5"],
        title="Liquidation Factor Trend with Uncertainty Bands",
        labels={"LF_Median": "Liquidation Factor (%)", "Week": "Week"}
    )
    fig.add_hline(y=96, line_dash="dash", line_color="green", 
                  annotation_text="Excellent (96%)")
    fig.add_hline(y=94, line_dash="dash", line_color="orange", 
                  annotation_text="Good (94%)")
    fig.update_layout(yaxis_range=[90, 100])
    st.plotly_chart(fig, use_container_width=True)

    # Distribution plot for latest week
    if len(uploaded_files) > 0:
        latest_week_name = df_sim['Week'].iloc[-1]
        latest_week_data = df_sim[df_sim['Week'] == latest_week_name]
        fig_hist = px.histogram(
            latest_week_data, x="LF", 
            title=f"LF Distribution - {latest_week_name}",
            labels={"LF": "Liquidation Factor (%)"},
            nbins=50
        )
        fig_hist.add_vline(x=latest_week_data['LF'].median(), line_dash="dash", 
                          annotation_text=f"Median: {latest_week_data['LF'].median():.2f}%")
        st.plotly_chart(fig_hist, use_container_width=True)

    # Download buttons
    col1, col2 = st.columns(2)
    with col1:
        st.download_button(
            "📊 Download LF Summary (CSV)",
            data=df_summary.to_csv(index=False).encode(),
            file_name="Liquidation_Factor_Summary.csv",
            mime="text/csv"
        )
    
    with col2:
        st.download_button(
            "📈 Download Full LF Simulations (CSV)",
            data=df_sim.to_csv(index=False).encode(),
            file_name="LF_Simulations_Detailed.csv",
            mime="text/csv"
        )

    # Technical details
    with st.expander("📋 Technical Details"):
        st.write("""
        **Liquidation Factor Calculation:**
        1. Total Pol in Cane = Cane Tons × (Pol % in Cane / 100)
        2. Pol Lost in Bagasse = Cane Tons × (Bagasse % / 100) × (Bagasse Pol % / 100)
        3. Pol Extracted = Total Pol in Cane - Pol Lost in Bagasse  
        4. LF = (Pol Extracted / Total Pol in Cane) × 100
        
        **Performance Benchmarks:**
        - Excellent: LF ≥ 96%
        - Good: LF ≥ 94%  
        - Needs Improvement: LF < 94%
        
        **Parameters with Uncertainty:**
        - Pol in Cane: ±0.2% standard deviation
        - Bagasse %: ±1.0% standard deviation
        - Bagasse Pol: ±0.05% standard deviation
        """)